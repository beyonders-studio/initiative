"""A community's credits, as the database keeps them.

Every spend is a row in ``credit_spends``, written by the system engine routed
to the community (``app.services.tenant.credits``). The trigger on it is the
only writer of ``credits``, and applies the spending rules there:

- **Two ways to spend.** A spend inserted settled (``settled_at`` set) was
  made after the work: it draws what is left and records the rest as
  ``uncovered``. One inserted unsettled is a reservation: refused when the
  community isn't ``active`` or what is left doesn't cover it, and drawing
  nothing then. A reservation is settled once, to what the work used: what
  it draws only goes down, and what the work used past the reservation is
  ``uncovered``.
- **What is left.** The allowance is drawn first, then the extras. A NULL
  allowance is unlimited. What is left of the allowance is the allowance less
  what this period drew from it, so raising it mid-month adds the difference
  and lowering it clamps what is left; the extras left are the extras less
  what was drawn from them, never below zero. Both come from the community's
  own ``public.guild_administration`` row, which billing writes. The pools
  the community draws on may leave less of the allowance: what each leaves of
  its ``monthly_credits`` this period is the least that is left
  (``public.pool_credits_left``, 20261209_0657).
- **A settle puts back** the part of a reservation that wasn't used, extras
  first. An allowance draw from a month that has already ended is not put
  back.
- **The period** is the UTC month. The first spend of a new one starts the
  allowance afresh; the extras carry on.
- **Exact to a tenth.** Every amount spent, drawn and totalled is a numeric
  with one decimal place; the allowance and the extras are whole credits.
- **Usage to billing.** Each spend recorded or settled sends the month's
  totals for its spender, in credits and units, to billing's change log
  (``public.billing_credit_usage``). ``credits.spent`` keeps this period's
  totals by spender, so a spend reads one row rather than the month's spends.

A spend is never deleted: its community's schema goes with the community.
"""

from __future__ import annotations

from app.db import gucs

#: The constraint a reservation the community can't cover is refused under.
NO_CREDITS_CONSTRAINT = "credits_cover"

_SECTION = """\
-- ===========================================================================
-- Credits (app.db.credits): the trigger on credit_spends is the only writer
-- of credits, and applies the spending rules.
-- ==========================================================================="""

#: A spender's totals (``{"credits", "units"}``) with ``p_credits`` added, and
#: the units ``p_add`` added and ``p_take`` taken away.
_ADD_UNITS = """
CREATE OR REPLACE FUNCTION public.fn_credit_totals(
    p_totals jsonb, p_credits numeric, p_add jsonb, p_take jsonb
) RETURNS jsonb
    LANGUAGE sql IMMUTABLE AS $totals$
SELECT jsonb_build_object(
    'credits', COALESCE((p_totals ->> 'credits')::numeric, 0) + p_credits,
    'units', COALESCE((
        SELECT jsonb_object_agg(meter, total)
          FROM (SELECT meter, sum(n)::bigint AS total
                  FROM (SELECT key AS meter, value::bigint AS n
                          FROM jsonb_each_text(COALESCE(p_totals -> 'units', '{}'))
                        UNION ALL
                        SELECT key, value::bigint FROM jsonb_each_text(p_add)
                        UNION ALL
                        SELECT key, -value::bigint FROM jsonb_each_text(p_take)) parts
                 GROUP BY meter) totals
    ), '{}'::jsonb))
$totals$;
"""


def _spends_fn() -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.fn_credit_spends() RETURNS trigger
    LANGUAGE plpgsql AS $credit_spends$
DECLARE
    v_community integer := {gucs.ROUTED_GUILD_ID};
    v_period text := to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM');
    v_allowance bigint;
    v_extra bigint;
    v_status text;
    v_held_period text;
    v_used numeric;
    v_extras_used numeric;
    v_spent jsonb;
    v_allowance_left numeric;
    v_extras_left numeric;
    v_back numeric;
    v_back_extras numeric;
    v_back_allowance numeric := 0;
    v_old_credits numeric := 0;
    v_old_units jsonb := '{{}}';
    v_totals jsonb;
    v_month_credits numeric;
    v_month_units jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a spend is kept' USING ERRCODE = '42501';
    END IF;
    IF v_community IS NULL
       OR TG_TABLE_SCHEMA IS DISTINCT FROM 'guild_' || v_community
       OR current_schema() IS DISTINCT FROM TG_TABLE_SCHEMA
    THEN
        RAISE EXCEPTION 'a spend is written routed to its community'
            USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.settled_at IS NOT NULL OR NEW.settled_at IS NULL
           OR NEW.key IS DISTINCT FROM OLD.key
           OR NEW.spender IS DISTINCT FROM OLD.spender
           OR NEW.period IS DISTINCT FROM OLD.period
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
        THEN
            RAISE EXCEPTION 'a reservation is settled once'
                USING ERRCODE = '42501';
        END IF;
        v_old_credits := OLD.credits;
        v_old_units := OLD.units;
    END IF;

    SELECT a.credit_allowance, a.extra_credits, g.status
      INTO v_allowance, v_extra, v_status
      FROM public.guild_administration a
      JOIN public.guilds g ON g.id = a.guild_id
     WHERE a.guild_id = v_community;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'a spend reads its community''s credits'
            USING ERRCODE = '42501';
    END IF;

    INSERT INTO credits (id, period) VALUES (1, v_period) ON CONFLICT (id) DO NOTHING;
    SELECT period, allowance_used, extras_used, spent
      INTO v_held_period, v_used, v_extras_used, v_spent
      FROM credits WHERE id = 1 FOR UPDATE;
    IF v_held_period IS DISTINCT FROM v_period THEN
        v_used := 0;
        v_spent := '{{}}';
    END IF;
    v_extras_left := greatest(v_extra - v_extras_used, 0);

    IF TG_OP = 'INSERT' THEN
        v_allowance_left := least(
            CASE WHEN v_allowance IS NULL THEN NULL
                 ELSE greatest(v_allowance - v_used, 0) END,
            public.pool_credits_left(v_period));
        IF NEW.settled_at IS NULL AND (
            v_status IS DISTINCT FROM 'active'
            OR NEW.credits > v_allowance_left + v_extras_left
        ) THEN
            RAISE EXCEPTION 'the credits left do not cover this'
                USING ERRCODE = '23514', CONSTRAINT = '{NO_CREDITS_CONSTRAINT}';
        END IF;
        NEW.period := v_period;
        NEW.from_allowance := CASE WHEN v_allowance_left IS NULL THEN NEW.credits
                                   ELSE least(NEW.credits, v_allowance_left) END;
        NEW.from_extras := least(NEW.credits - NEW.from_allowance, v_extras_left);
        NEW.uncovered := NEW.credits - NEW.from_allowance - NEW.from_extras;
        v_used := v_used + NEW.from_allowance;
        v_extras_used := v_extras_used + NEW.from_extras;
    ELSE
        v_back := OLD.credits - least(NEW.credits, OLD.credits);
        v_back_extras := least(v_back, OLD.from_extras);
        IF OLD.period = v_period THEN
            v_back_allowance := least(v_back - v_back_extras, OLD.from_allowance);
        END IF;
        NEW.from_extras := OLD.from_extras - v_back_extras;
        NEW.from_allowance := OLD.from_allowance - v_back_allowance;
        NEW.uncovered := OLD.uncovered + greatest(NEW.credits - OLD.credits, 0);
        v_used := v_used - v_back_allowance;
        v_extras_used := v_extras_used - v_back_extras;
    END IF;

    IF NEW.period = v_period THEN
        v_totals := public.fn_credit_totals(
            v_spent -> NEW.spender, NEW.credits - v_old_credits, NEW.units, v_old_units);
        v_spent := jsonb_set(v_spent, ARRAY[NEW.spender], v_totals);
    ELSE
        -- A month that has ended: its totals, read from its spends.
        SELECT COALESCE(sum(s.credits), 0) INTO v_month_credits
          FROM credit_spends s
         WHERE s.spender = NEW.spender AND s.period = NEW.period;
        SELECT COALESCE(jsonb_object_agg(u.meter, u.total), '{{}}') INTO v_month_units
          FROM (SELECT e.meter, sum(e.n::bigint) AS total
                  FROM credit_spends s, jsonb_each_text(s.units) AS e(meter, n)
                 WHERE s.spender = NEW.spender AND s.period = NEW.period
                 GROUP BY e.meter) u;
        v_totals := public.fn_credit_totals(
            jsonb_build_object('credits', v_month_credits, 'units', v_month_units),
            NEW.credits - v_old_credits, NEW.units, v_old_units);
    END IF;

    UPDATE credits
       SET period = v_period, allowance_used = v_used,
           extras_used = v_extras_used, spent = v_spent
     WHERE id = 1;
    PERFORM public.billing_credit_usage(
        NEW.spender, NEW.period, (v_totals ->> 'credits')::numeric, v_totals -> 'units');
    RETURN NEW;
END;
$credit_spends$;
"""


#: The trigger, on each community's spends.
_TRIGGER = (
    "CREATE OR REPLACE TRIGGER tr_credit_spends "
    "BEFORE INSERT OR UPDATE OR DELETE ON credit_spends FOR EACH ROW "
    "EXECUTE FUNCTION public.fn_credit_spends();"
)


def render_credits_ddl() -> str:
    """The trigger on ``credit_spends``, for one guild schema."""
    return f"{_SECTION}\n{_TRIGGER}"


def render_credit_fns() -> str:
    """The shared functions the trigger calls, written once for every guild."""
    return f"{_ADD_UNITS}\n{_spends_fn()}"
