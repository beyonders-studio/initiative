/**
 * What this widget calls itself, in every language it supports.
 *
 * Names and option labels live in the module rather than in the app's locale
 * files: a marketplace widget has to be able to name itself without an app
 * release, and the built-ins get no special treatment. Binding *source* labels
 * stay plugin-owned — they name our endpoints and are shared by every widget.
 */
const meta = {
  name: {
    en: "Chart",
    de: "Diagramm",
    es: "Gráfico",
    fr: "Graphique",
  },
  description: {
    en: "A series drawn as bars, a line, a filled area, or slices of a whole.",
    de: "Eine Datenreihe als Balken, Linie, gefüllte Fläche oder Kreisdiagramm.",
    es: "Una serie dibujada como barras, línea, área rellena o porciones de un total.",
    fr: "Une série affichée en barres, en courbe, en aire remplie ou en parts d'un tout.",
  },
  options: {
    mark: {
      label: {
        en: "Chart type",
        de: "Diagrammtyp",
        es: "Tipo de gráfico",
        fr: "Type de graphique",
      },
      values: {
        bar: {
          en: "Bar",
          de: "Balken",
          es: "Barras",
          fr: "Barres",
        },
        line: {
          en: "Line",
          de: "Linie",
          es: "Líneas",
          fr: "Courbe",
        },
        area: {
          en: "Area",
          de: "Fläche",
          es: "Área",
          fr: "Aire",
        },
        pie: {
          en: "Pie",
          de: "Kreis",
          es: "Circular",
          fr: "Secteurs",
        },
      },
    },
    stacked: {
      label: {
        en: "Stacked",
        de: "Gestapelt",
        es: "Apilado",
        fr: "Empilé",
      },
      values: {
        true: {
          en: "Stacked",
          de: "Gestapelt",
          es: "Apilado",
          fr: "Empilé",
        },
        false: {
          en: "Side by side",
          de: "Nebeneinander",
          es: "Lado a lado",
          fr: "Côte à côte",
        },
      },
    },
    sort: {
      label: { en: "Order", de: "Reihenfolge", es: "Orden", fr: "Ordre" },
      values: {
        source: {
          en: "As the data comes",
          de: "Wie die Daten kommen",
          es: "Según llegan los datos",
          fr: "Dans l'ordre des données",
        },
        value_desc: {
          en: "Largest first",
          de: "Größte zuerst",
          es: "Mayor primero",
          fr: "Le plus grand d'abord",
        },
        value_asc: {
          en: "Smallest first",
          de: "Kleinste zuerst",
          es: "Menor primero",
          fr: "Le plus petit d'abord",
        },
        label: {
          en: "By name",
          de: "Nach Name",
          es: "Por nombre",
          fr: "Par nom",
        },
      },
    },
    limit: {
      label: {
        en: "How many categories",
        de: "Wie viele Kategorien",
        es: "Cuántas categorías",
        fr: "Combien de catégories",
      },
      values: {
        all: { en: "All of them", de: "Alle", es: "Todas", fr: "Toutes" },
        5: {
          en: "Top 5, rest as Other",
          de: "Top 5, Rest als Sonstige",
          es: "Las 5 mayores, resto como Otros",
          fr: "Les 5 premières, reste en Autres",
        },
        8: {
          en: "Top 8, rest as Other",
          de: "Top 8, Rest als Sonstige",
          es: "Las 8 mayores, resto como Otros",
          fr: "Les 8 premières, reste en Autres",
        },
        12: {
          en: "Top 12, rest as Other",
          de: "Top 12, Rest als Sonstige",
          es: "Las 12 mayores, resto como Otros",
          fr: "Les 12 premières, reste en Autres",
        },
      },
    },
    orientation: {
      label: { en: "Direction", de: "Ausrichtung", es: "Dirección", fr: "Orientation" },
      values: {
        columns: {
          en: "Columns",
          de: "Säulen",
          es: "Columnas",
          fr: "Colonnes",
        },
        bars: {
          en: "Bars, for long names",
          de: "Balken, für lange Namen",
          es: "Barras, para nombres largos",
          fr: "Barres, pour les noms longs",
        },
      },
    },
    values: {
      label: {
        en: "Show values on",
        de: "Werte anzeigen bei",
        es: "Mostrar valores en",
        fr: "Afficher les valeurs sur",
      },
      values: {
        none: { en: "Nothing", de: "Nichts", es: "Nada", fr: "Rien" },
        extremes: {
          en: "The highest and lowest",
          de: "Höchster und niedrigster Wert",
          es: "El mayor y el menor",
          fr: "Le plus haut et le plus bas",
        },
        end: {
          en: "The last point",
          de: "Dem letzten Punkt",
          es: "El último punto",
          fr: "Le dernier point",
        },
      },
    },
    emphasis: {
      label: { en: "Highlight", de: "Hervorheben", es: "Destacar", fr: "Mettre en avant" },
      values: {
        none: {
          en: "Nothing — every series in color",
          de: "Nichts – alle Reihen farbig",
          es: "Nada: todas las series en color",
          fr: "Rien — toutes les séries en couleur",
        },
        largest: {
          en: "The largest series",
          de: "Die größte Reihe",
          es: "La serie mayor",
          fr: "La plus grande série",
        },
        last: {
          en: "The last series",
          de: "Die letzte Reihe",
          es: "La última serie",
          fr: "La dernière série",
        },
      },
    },
    target: {
      label: { en: "Target", de: "Ziel", es: "Objetivo", fr: "Objectif" },
    },
    target_date: {
      label: {
        en: "Target date",
        de: "Zieldatum",
        es: "Fecha objetivo",
        fr: "Date cible",
      },
    },
  },
};

/**
 * This widget's own output, in every language it speaks.
 *
 * Beside `meta` and for the same reason: a column heading and an empty-state
 * line are the widget's words, and there is no app locale file a marketplace
 * widget could add itself to. The host hands `render` the viewer's language
 * tag; `say` picks from here. Formatting numbers and dates is still the host's
 * job — the sandbox has no locale data and no timezone.
 */
const strings = {
  target: { en: "Target", de: "Ziel", es: "Objetivo", fr: "Objectif" },
  reached: { en: "Reached", de: "Erreicht", es: "Alcanzado", fr: "Atteint" },
  missed: { en: "Missed", de: "Verfehlt", es: "No alcanzado", fr: "Manqué" },
  onTrack: { en: "On track", de: "Im Plan", es: "En camino", fr: "En bonne voie" },
  behind: { en: "Behind", de: "Im Rückstand", es: "Con retraso", fr: "En retard" },
  // "{n}" is how far there is still to go.
  toGo: { en: "{n} to go", de: "noch {n}", es: "faltan {n}", fr: "encore {n}" },
  noRows: {
    en: "Nothing to show",
    de: "Nichts anzuzeigen",
    es: "Nada que mostrar",
    fr: "Rien à afficher",
  },
  noNumeric: {
    en: "No numeric column to plot",
    de: "Keine Zahlenspalte zum Zeichnen",
    es: "Ninguna columna numérica que representar",
    fr: "Aucune colonne numérique à tracer",
  },
  other: { en: "Other", de: "Sonstige", es: "Otros", fr: "Autres" },
  series: { en: "Series", de: "Reihe", es: "Serie", fr: "Série" },
  blank: { en: "None", de: "Keine", es: "Ninguno", fr: "Aucun" },
};

/** One day, in milliseconds. */
const DAY = 86400000;

/**
 * The target the options set, and the moment it is due: the end of its day.
 * `null` without a target.
 */
function targetOf(config) {
  const value = config.target === undefined || config.target === "" ? NaN : Number(config.target);
  if (!Number.isFinite(value)) return null;
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(config.target_date || "");
  const due = day ? Date.UTC(Number(day[1]), Number(day[2]) - 1, Number(day[3])) + DAY - 1 : null;
  return { value: value, due: due };
}

/**
 * Where a number stands against its target.
 *
 * Reached once it gets there, and missed once the day has passed without it.
 * Before then, a straight line through the points drawn so far says whether it
 * gets there by the day: on track, or behind. With no day, or too few points to
 * draw a line through, it is only so far to go. `down` is a target to come down
 * to rather than to climb to.
 *
 * @param {{t: number, y: number}[]} points earliest first, `t` in epoch ms
 */
function pace(points, current, target, due, down) {
  if (down ? current <= target : current >= target) return "reached";
  if (due !== null && due < Date.now()) return "missed";
  if (due === null || points.length < 2) return "toGo";
  // In days from the first point, which keeps the sums well inside a double.
  const origin = points[0].t;
  const days = points.map((point) => (point.t - origin) / DAY);
  let meanT = 0;
  let meanY = 0;
  for (let index = 0; index < points.length; index++) {
    meanT += days[index];
    meanY += points[index].y;
  }
  meanT /= points.length;
  meanY /= points.length;
  let across = 0;
  let spread = 0;
  for (let index = 0; index < points.length; index++) {
    across += (days[index] - meanT) * (points[index].y - meanY);
    spread += (days[index] - meanT) * (days[index] - meanT);
  }
  if (spread === 0) return "toGo";
  const lands = meanY + (across / spread) * ((due - origin) / DAY - meanT);
  return (down ? lands <= target : lands >= target) ? "onTrack" : "behind";
}

/** The tone each standing is drawn in. "To go" keeps the widget's own. */
const PACE_TONES = {
  reached: "positive",
  onTrack: "positive",
  behind: "warning",
  missed: "negative",
};

/** A number as plain text: whole, or to two places, or to two significant
 *  digits where two places would read a small number as nothing. */
function plain(value) {
  if (Number.isInteger(value)) return String(value);
  const rounded = Math.round(value * 100) / 100;
  return String(rounded !== 0 ? rounded : Number(value.toPrecision(2)));
}

/** A standing in words: "On track", or how far there is still to go. */
function standing(say, state, current, target) {
  if (state !== "toGo") return say(state);
  return say("toGo").replace("{n}", plain(Math.abs(target - current)));
}

/**
 * Built-in: chart — a series drawn as bars, lines, an area, or slices.
 *
 * The workhorse: the `bar_chart`/`line_chart`/`area_chart`/`pie_chart`/
 * `stacked_bar_chart` presets are all this module with a fixed `mark`.
 *
 * What it grew: an order, a category ceiling, a direction, selective value
 * labels, and emphasis. The ceiling is the one worth explaining — past its slot
 * count a categorical palette has no more distinguishable colors, so a chart
 * with thirty projects on it cannot be read however it is drawn. Folding the
 * tail into one "Other" is the honest answer; inventing a thirtieth color is
 * not.
 *
 * @param {import("../dataShapes").WidgetData} data
 * @param {import("../dataShapes").WidgetConfig} config
 */
function render(data, config, context) {
  // The viewer's language, and this module's own words in it. An older host
  // that passes no context leaves this at English rather than failing.
  const lang = context?.locale || "en";
  const say = (key) => {
    const entry = strings[key] || {};
    return entry[lang] || entry[lang.split("-")[0]] || entry.en || key;
  };
  const mark = config.mark || "bar";
  const stacked = config.stacked === "true";
  const sort = config.sort || "source";
  const limit = config.limit === "all" || !config.limit ? 0 : Number(config.limit) || 0;
  const horizontal = config.orientation === "bars";
  const labels = config.values && config.values !== "none" ? config.values : undefined;
  const emphasis = config.emphasis || "none";

  const empty = (message) => ({ v: 1, scene: { kind: "empty", message } });

  /** What the folded tail is called. */
  const OTHER_LABEL = say("other");

  /** Which series gets to keep its color when the rest go gray. */
  const emphasisIndex = (series) => {
    if (emphasis === "none" || series.length < 2) return undefined;
    if (emphasis === "last") return series.length - 1;
    let best = 0;
    let bestTotal = -Infinity;
    for (let index = 0; index < series.length; index++) {
      let total = 0;
      for (const point of series[index].points) total += point.y;
      if (total > bestTotal) {
        bestTotal = total;
        best = index;
      }
    }
    return best;
  };

  const chart = (series, xLabel, yLabel, xTime) => {
    const scene = {
      kind: "series",
      mark: mark,
      series: series,
      stacked: stacked || undefined,
      xLabel: xLabel || undefined,
      yLabel: yLabel || undefined,
      xTime: xTime || undefined,
      // A legend earns its space only once there is more than one series.
      showLegend: series.length > 1,
      labels: labels,
      horizontal: horizontal && mark === "bar" ? true : undefined,
      // Chosen among the series themselves, which come first: a comparison
      // wears the color of the one it compares.
      emphasis: emphasisIndex(series.filter((each) => each.comparisonOf === undefined)),
    };
    return { v: 1, scene: scene };
  };

  /**
   * Order the categories and cap how many are drawn — once, across every
   * series.
   *
   * Arranging each series on its own looks equivalent and is not: two series
   * sorted by their own values disagree about the order, and two series capped
   * on their own keep *different* categories, so the merged chart silently
   * drops the halves that did not survive on both sides. The cut is therefore
   * made on each category's total across all series, and every series is then
   * mapped onto that one shared order.
   *
   * Pie slices always read as a share of a whole, so the largest belongs first
   * whatever the chosen order says; everything else keeps the order asked for,
   * and "source" is meaningful more often than not (a day sequence, a workflow
   * order).
   */
  const arrangeAll = (list) => {
    const totals = new Map();
    const seen = [];
    for (const series of list) {
      for (const point of series.points) {
        const key = String(point.x);
        let entry = totals.get(key);
        if (!entry) {
          entry = { x: point.x, total: 0 };
          totals.set(key, entry);
          // A moment only the comparison has goes where it falls among the
          // current period's.
          const next =
            series.comparisonOf !== undefined && xTime && typeof point.x === "number"
              ? seen.findIndex((other) => typeof other.x === "number" && other.x > point.x)
              : -1;
          if (next < 0) seen.push(entry);
          else seen.splice(next, 0, entry);
        }
        // The order and the cut are the current period's; a comparison only
        // adds the categories it alone had.
        if (series.comparisonOf === undefined) entry.total += point.y;
      }
    }

    let order = seen;
    if (sort === "value_desc" || mark === "pie") {
      order = seen.slice().sort((a, b) => b.total - a.total);
    } else if (sort === "value_asc") {
      order = seen.slice().sort((a, b) => a.total - b.total);
    } else if (sort === "label") {
      order = seen.slice().sort((a, b) => String(a.x).localeCompare(String(b.x)));
    }

    // The tail becomes one category rather than more colors, chosen by total so
    // "Other" is genuinely the small remainder.
    let kept = order;
    let keptKeys = null;
    if (limit && order.length > limit) {
      const byValue = order.slice().sort((a, b) => b.total - a.total);
      keptKeys = {};
      for (let index = 0; index < limit; index++) keptKeys[String(byValue[index].x)] = true;
      // A category genuinely called "Other" joins the fold instead of sitting
      // beside it. A chart has one bar per label and the renderer merges points
      // by label, so two of them would not draw as two — one would quietly
      // replace the other. Folding the collider keeps every value counted, and
      // it is reachable in practice: the label is translated, so a project
      // named "Sonstige" collides for a German reader and not for an English
      // one.
      delete keptKeys[OTHER_LABEL];
      kept = order.filter((entry) => keptKeys[String(entry.x)]);
    }

    return list.map((series) => {
      const byX = new Map();
      for (const point of series.points) byX.set(String(point.x), point);

      const points = [];
      for (const entry of kept) {
        const point = byX.get(String(entry.x));
        // A category this series never had stays absent rather than becoming a
        // zero it never reported; the renderer merges on x and leaves the gap.
        if (point) points.push({ x: entry.x, y: point.y, label: point.label });
      }
      if (keptKeys) {
        // Every series folds its own tail, so the "Other" bar is whole rather
        // than one series' share of it. Zero is the true value for a series
        // with nothing in the tail.
        let rest = 0;
        for (const point of series.points) {
          if (!keptKeys[String(point.x)]) rest += point.y;
        }
        points.push({ x: OTHER_LABEL, y: rest });
      }

      const arranged = { name: series.name, points: points };
      if (series.tone) arranged.tone = series.tone;
      if (series.comparisonOf !== undefined) arranged.comparisonOf = series.comparisonOf;
      return arranged;
    });
  };

  // Which columns fill this widget's slots, resolved by the host. `value` is
  // repeatable, so a statement returning several numbers draws several series
  // without the author saying so twice.
  const slots = context?.slots || {};
  const labelAt = (slots.label || [])[0];
  const valueColumns = slots.value || [];

  const rows = data.rows || [];
  if (!rows.length) return empty(say("noRows"));
  if (!valueColumns.length) return empty(say("noNumeric"));

  const columns = data.columns || [];
  const nameOf = (index) => (columns[index] ? columns[index].name : say("series"));

  // A date label is a moment in epoch milliseconds. It stays a number, and the
  // scene says which period each point is — the unit the statement rounded
  // the column to, or a day for a plain date — so the app can label it
  // "Mar 2026" or "Q1 2026" rather than printing the raw number.
  const GRAINS = ["day", "week", "month", "quarter", "year"];
  const labelColumn = labelAt !== undefined ? columns[labelAt] : undefined;
  const xTime =
    labelColumn && labelColumn.type === "date"
      ? GRAINS.indexOf(labelColumn.grain) >= 0
        ? labelColumn.grain
        : "day"
      : undefined;

  const labelOf = (row, rowIndex) => {
    if (labelAt === undefined || row[labelAt] === null) return rowIndex + 1;
    if (xTime && typeof row[labelAt] === "number") return row[labelAt];
    return String(row[labelAt]);
  };

  /** The most series a chart draws. */
  const MAX_SERIES = 12;

  /** Where a split's folded groups collect: a key of its own, so it is never
   *  mistaken for a split value that reads "Other". */
  const FOLDED = {};

  /**
   * One series per value of the split column, for each measure: points per
   * sprint, one series per status. Rows that share a label and a split value
   * add up.
   *
   * A group is keyed by the split value itself, so a blank and a value that
   * reads like the blank's label stay two series; the name is only what the
   * legend says.
   *
   * Past the ceiling, the groups kept are the largest by the first measure,
   * the same ones for every measure, and each measure folds the rest into an
   * "Other" of its own, so a count and a sum of hours are never added up.
   *
   * Every series carries every category, at zero where it has no rows: a
   * count of nothing is zero, and the categories are ordered by the first
   * series that has them, so a gap would move a category that only a later
   * series has to the end.
   *
   * With no split column every row is in one group, which is how a pie adds
   * up the rows that share a label.
   */
  const groupedSeries = (splitAt) => {
    const measures = valueColumns.slice(0, MAX_SERIES);
    const categories = new Map();
    const groups = new Map();
    const add = (points, x, y) => {
      const key = String(x);
      const point = points.get(key);
      if (point) point.y += y;
      else points.set(key, { x: x, y: y });
    };
    const group = (value) => ({ value: value, total: 0, points: measures.map(() => new Map()) });

    rows.forEach((row, rowIndex) => {
      const x = labelOf(row, rowIndex);
      if (!categories.has(String(x))) categories.set(String(x), x);
      const value = splitAt === undefined ? undefined : (row[splitAt] ?? null);
      if (!groups.has(value)) groups.set(value, group(value));
      const into = groups.get(value);
      measures.forEach((index, at) => {
        const y = typeof row[index] === "number" ? row[index] : 0;
        add(into.points[at], x, y);
        if (at === 0) into.total += y;
      });
    });

    let kept = [...groups.values()];
    const perMeasure = Math.max(1, Math.floor(MAX_SERIES / measures.length));
    if (kept.length > perMeasure) {
      const largest = new Set(
        kept
          .slice()
          .sort((a, b) => b.total - a.total)
          .slice(0, perMeasure - 1)
      );
      const folded = group(FOLDED);
      for (const held of kept) {
        if (largest.has(held)) continue;
        held.points.forEach((points, at) => {
          for (const point of points.values()) add(folded.points[at], point.x, point.y);
        });
      }
      kept = kept.filter((held) => largest.has(held)).concat([folded]);
    }

    const groupName = (value) =>
      value === FOLDED ? OTHER_LABEL : value === null ? say("blank") : String(value);
    const nameFor = (value, index) => {
      if (splitAt === undefined) return nameOf(index);
      if (measures.length === 1) return groupName(value);
      return `${groupName(value)} · ${nameOf(index)}`;
    };
    const series = [];
    for (const held of kept) {
      measures.forEach((index, at) => {
        series.push({
          name: nameFor(held.value, index),
          points: [...categories].map(([key, x]) => held.points[at].get(key) || { x: x, y: 0 }),
        });
      });
    }
    return series;
  };

  // A pie is one series, parts of a whole, and draws only that one: split, it
  // would show one group's numbers as the whole. So it does not split, and the
  // rows that share a label add up into one slice.
  const splitAt = (slots.series || [])[0];
  const series =
    splitAt !== undefined
      ? groupedSeries(mark === "pie" ? undefined : splitAt)
      : valueColumns.slice(0, MAX_SERIES).map((index) => ({
          name: nameOf(index),
          points: rows.map((row, rowIndex) => ({
            x: labelOf(row, rowIndex),
            y: typeof row[index] === "number" ? row[index] : 0,
          })),
        }));

  /**
   * How many of *unit* the day *to* is after the day *from*, each at midnight
   * UTC, counted as a calendar counts them: the weeks between their Mondays,
   * the months between their months.
   */
  const unitsBetween = (from, to, unit) => {
    const a = new Date(from);
    const b = new Date(to);
    const years = b.getUTCFullYear() - a.getUTCFullYear();
    if (unit === "year") return years;
    if (unit === "quarter") {
      return years * 4 + Math.floor(b.getUTCMonth() / 3) - Math.floor(a.getUTCMonth() / 3);
    }
    if (unit === "month") return years * 12 + b.getUTCMonth() - a.getUTCMonth();
    const monday = (day) => day - ((new Date(day).getUTCDay() + 6) % 7) * DAY;
    if (unit === "week") return Math.round((monday(to) - monday(from)) / (7 * DAY));
    return Math.round((to - from) / DAY);
  };

  /** The moment *count* of *unit* after *moment*. */
  const later = (moment, count, unit) => {
    if (unit === "day" || unit === "week") return moment + count * (unit === "week" ? 7 : 1) * DAY;
    const day = new Date(moment);
    const months = unit === "year" ? 12 * count : unit === "quarter" ? 3 * count : count;
    return Date.UTC(day.getUTCFullYear(), day.getUTCMonth() + months, day.getUTCDate());
  };

  /**
   * Each measure over the Date range's comparison, read against its own series
   * and named with the comparison's days.
   *
   * A moment sits where it falls in the current period: as many of its unit
   * after the current period's first day as it is after the comparison's, so
   * a day either period has no row for stays a gap. The comparison's own day
   * rides along for the tooltip. A category is the same category in both, so
   * it is matched by name. A pie is one whole and a split is a series per
   * group, so neither draws one.
   */
  const versus = data.compare;
  const shift =
    xTime && versus && typeof versus.first === "number" && typeof versus.compareFirst === "number"
      ? unitsBetween(versus.compareFirst, versus.first, xTime)
      : 0;
  const compared =
    versus?.rows?.length && mark !== "pie" && splitAt === undefined
      ? series.map((current, at) => ({
          name: `${current.name} · ${versus.caption}`,
          comparisonOf: at,
          points: versus.rows.map((row, rowIndex) => {
            const own = labelOf(row, rowIndex);
            const value = row[valueColumns[at]];
            const y = typeof value === "number" ? value : 0;
            return xTime && typeof own === "number"
              ? { x: later(own, shift, xTime), y: y, label: own }
              : { x: own, y: y };
          }),
        }))
      : [];

  /**
   * The target as a line across the chart, labelled with how the data is doing.
   *
   * The standing is read off one measure over time: the only series, or the
   * stack's total. Side-by-side series, or categories rather than moments, have
   * no one line to read it from, so there the target is only marked. A target
   * below where the line starts is one to come down to.
   *
   * It is read from every point, before the category ceiling folds any of them
   * into "Other": the latest moment is the one a target is measured at.
   */
  const withTarget = (drawn, measured) => {
    const goal = targetOf(config);
    if (!goal || mark === "pie") return drawn;
    let label = `${say("target")} ${plain(goal.value)}`;
    if (xTime && (measured.length === 1 || stacked)) {
      const totals = new Map();
      for (const each of measured) {
        for (const point of each.points) {
          if (typeof point.x !== "number") continue;
          totals.set(point.x, (totals.get(point.x) || 0) + point.y);
        }
      }
      const points = [...totals].map(([t, y]) => ({ t: t, y: y })).sort((a, b) => a.t - b.t);
      if (points.length) {
        const current = points[points.length - 1].y;
        const down = goal.value < points[0].y;
        const state = pace(points, current, goal.value, goal.due, down);
        label += ` · ${standing(say, state, current, goal.value)}`;
      }
    }
    drawn.scene.target = goal.value;
    drawn.scene.targetLabel = label;
    return drawn;
  };

  return withTarget(
    chart(
      arrangeAll(series.concat(compared)),
      labelAt !== undefined && columns[labelAt] ? columns[labelAt].name : undefined,
      undefined,
      xTime
    ),
    series
  );
}
