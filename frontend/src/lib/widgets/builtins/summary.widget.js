/**
 * What this widget calls itself, in every language it supports.
 *
 * Names and option labels live in the module rather than in the app's locale
 * files: a marketplace widget has to be able to name itself without an app
 * release, and the built-ins get no special treatment.
 */
const meta = {
  name: {
    en: "Summary",
    de: "Zusammenfassung",
    es: "Resumen",
    fr: "Résumé",
  },
  description: {
    en: "One thing in full: a task, a project, a page or one section of it, a sheet, an event. Everybody sees it as they may see it.",
    de: "Eine Sache vollständig: eine Aufgabe, ein Projekt, eine Seite oder ein Abschnitt davon, eine Tabelle, ein Termin. Alle sehen sie so, wie sie sie sehen dürfen.",
    es: "Una cosa completa: una tarea, un proyecto, una página o una sección, una hoja, un evento. Cada persona la ve como puede verla.",
    fr: "Un élément en entier : une tâche, un projet, une page ou l'une de ses sections, une feuille, un événement. Chacun le voit comme il peut le voir.",
  },
};

/**
 * This widget's own output, in every language it speaks: the names of the
 * tools' own fields and of their values, beside `meta` for the same reason.
 * A property or a plug-in's field arrives with its own name.
 */
const strings = {
  choose: {
    en: "Choose something to summarize",
    de: "Wählen Sie etwas zum Zusammenfassen",
    es: "Elige algo que resumir",
    fr: "Choisissez un élément à résumer",
  },
  sectionMissing: {
    en: "That section is no longer on the page",
    de: "Dieser Abschnitt ist nicht mehr auf der Seite",
    es: "Esa sección ya no está en la página",
    fr: "Cette section n'est plus sur la page",
  },
  truncated: {
    en: "There is more: open it to read the rest",
    de: "Es gibt mehr: Öffnen Sie es, um den Rest zu lesen",
    es: "Hay más: ábrelo para leer el resto",
    fr: "Il y a plus : ouvrez-le pour lire la suite",
  },
  done: { en: "Done", de: "Erledigt", es: "Hecho", fr: "Terminé" },
  question: { en: "Question", de: "Frage", es: "Pregunta", fr: "Question" },
  answered: { en: "Answered", de: "Beantwortet", es: "Respuestas", fr: "Réponses" },
  yes: { en: "Yes", de: "Ja", es: "Sí", fr: "Oui" },
  no: { en: "No", de: "Nein", es: "No", fr: "Non" },
  units: { en: "B KB MB GB TB", de: "B KB MB GB TB", es: "B KB MB GB TB", fr: "o Ko Mo Go To" },
  "field.start": { en: "Start", de: "Beginn", es: "Inicio", fr: "Début" },
  "field.end": { en: "End", de: "Ende", es: "Fin", fr: "Fin" },
  "field.status": { en: "Status", de: "Status", es: "Estado", fr: "Statut" },
  "field.assignees": {
    en: "Assignees",
    de: "Zuständig",
    es: "Asignados",
    fr: "Responsables",
  },
  "field.priority": { en: "Priority", de: "Priorität", es: "Prioridad", fr: "Priorité" },
  "field.due": { en: "Due", de: "Fällig", es: "Vence", fr: "Échéance" },
  "field.type": { en: "Type", de: "Typ", es: "Tipo", fr: "Type" },
  "field.address": { en: "Address", de: "Adresse", es: "Dirección", fr: "Adresse" },
  "field.size": { en: "Size", de: "Größe", es: "Tamaño", fr: "Taille" },
  "field.file_name": {
    en: "File name",
    de: "Dateiname",
    es: "Nombre de archivo",
    fr: "Nom du fichier",
  },
  "field.versions": { en: "Version", de: "Version", es: "Versión", fr: "Version" },
  "field.updated": { en: "Updated", de: "Aktualisiert", es: "Actualizado", fr: "Mis à jour" },
  "field.starts": { en: "Starts", de: "Beginnt", es: "Empieza", fr: "Commence" },
  "field.ends": { en: "Ends", de: "Endet", es: "Termina", fr: "Se termine" },
  "field.repeats": { en: "Repeats", de: "Wiederholt sich", es: "Se repite", fr: "Se répète" },
  "field.location": { en: "Location", de: "Ort", es: "Lugar", fr: "Lieu" },
  "field.rsvp.accepted": { en: "Going", de: "Zugesagt", es: "Asistirán", fr: "Participent" },
  "field.rsvp.tentative": { en: "Maybe", de: "Vielleicht", es: "Quizás", fr: "Peut-être" },
  "field.rsvp.declined": {
    en: "Not going",
    de: "Abgesagt",
    es: "No asistirán",
    fr: "Ne participent pas",
  },
  "field.rsvp.pending": {
    en: "No answer yet",
    de: "Noch keine Antwort",
    es: "Sin respuesta",
    fr: "Pas encore répondu",
  },
  "field.author": { en: "Posted by", de: "Verfasst von", es: "Publicado por", fr: "Publié par" },
  "field.posted": { en: "Posted", de: "Veröffentlicht", es: "Publicado", fr: "Publié le" },
  "field.contact": { en: "Type", de: "Art", es: "Tipo", fr: "Type" },
  "field.emails": { en: "Email", de: "E-Mail", es: "Correo", fr: "E-mail" },
  "field.phones": { en: "Phone", de: "Telefon", es: "Teléfono", fr: "Téléphone" },
  "field.addresses": { en: "Address", de: "Adresse", es: "Dirección", fr: "Adresse" },
  "field.websites": { en: "Website", de: "Website", es: "Sitio web", fr: "Site web" },
  "field.responses": { en: "Responses", de: "Antworten", es: "Respuestas", fr: "Réponses" },
  "field.tags": { en: "Tags", de: "Tags", es: "Etiquetas", fr: "Étiquettes" },
  "priority.low": { en: "Low", de: "Niedrig", es: "Baja", fr: "Basse" },
  "priority.medium": { en: "Medium", de: "Mittel", es: "Media", fr: "Moyenne" },
  "priority.high": { en: "High", de: "Hoch", es: "Alta", fr: "Haute" },
  "priority.urgent": { en: "Urgent", de: "Dringend", es: "Urgente", fr: "Urgente" },
  "contact.person": { en: "Person", de: "Person", es: "Persona", fr: "Personne" },
  "contact.organization": {
    en: "Organization",
    de: "Organisation",
    es: "Organización",
    fr: "Organisation",
  },
};

/**
 * Built-in: summary — one thing in full, read-only.
 *
 * The server reads the thing as the person reading, whatever the dashboard
 * runs as, and answers in the parts every tool shares: a picture, words, a
 * checklist, a progress, fields, a board, a list, tables and answers. This
 * draws whichever parts arrive, in that order, and knows nothing of kinds:
 * what it says first, then what it is, then what it holds.
 *
 * @param {import("../dataShapes").WidgetData} data
 */
function render(data, _config, context) {
  const lang = context?.locale || "en";
  const resolve = (entry) => {
    const table = entry || {};
    return table[lang] || table[lang.split("-")[0]] || table.en;
  };
  const say = (key) => resolve(strings[key]);

  const summary = data.source === "summary" ? data.summary : null;
  if (!summary) return { v: 4, scene: { kind: "empty", message: say("choose") } };

  const ref = (thing) => {
    const out = { community_id: thing.community_id, kind: thing.kind, id: thing.id };
    if (thing.anchor) out.anchor = thing.anchor;
    return out;
  };
  const caption = (text, tone) => ({ kind: "text", variant: "caption", text, tone });

  const bytes = (size) => {
    const units = say("units").split(" ");
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
      size /= 1024;
      unit++;
    }
    const shown = unit && size < 10 ? size.toFixed(1) : String(Math.round(size));
    return (lang.startsWith("en") ? shown : shown.replace(".", ",")) + " " + units[unit];
  };

  /** A value as a table cell: a moment or a day the host formats, the
   *  widget's own words for yes, no and the tools' own values. */
  const cell = (type, value, key) => {
    if (value === null || value === undefined) return null;
    if (type === "date") return { value, format: "date" };
    if (type === "day") return { value, format: "date-only" };
    if (type === "boolean") return say(value ? "yes" : "no");
    if (type === "names") return Array.isArray(value) ? value.join(", ") : String(value);
    if (key === "size" && typeof value === "number") return bytes(value);
    if (key === "priority" || key === "contact") return say(key + "." + value) || value;
    return value;
  };

  // The badge a task's card wears for each priority.
  const priorityTones = { low: "muted", medium: "accent", high: "warning", urgent: "negative" };

  const card = (entry) => {
    const out = { title: entry.title };
    if (entry.chips?.length) out.chips = entry.chips;
    if (typeof entry.date === "number") out.date = entry.date;
    if (entry.date_only) out.date_only = true;
    if (entry.late) out.tone = "negative";
    if (entry.open) out.open = ref(entry.open);
    return out;
  };

  const parts = [
    { kind: "text", variant: "heading", text: summary.name, open: ref(summary.thing) },
  ];
  if (summary.section_missing) parts.push(caption(say("sectionMissing"), "warning"));

  if (summary.picture) parts.push({ kind: "image", item: ref(summary.thing) });

  const text = summary.text;
  if (text && (text.markdown || text.doc)) {
    parts.push(
      text.doc ? { kind: "rich", doc: text.doc } : { kind: "rich", markdown: text.markdown }
    );
    if (text.truncated) parts.push(caption(say("truncated"), "muted"));
  }

  // A checklist draws as the editor's own check list, read-only.
  const checklist = summary.checklist || [];
  if (checklist.length) {
    const words = (value) => ({
      type: "text",
      version: 1,
      text: value,
      format: 0,
      detail: 0,
      mode: "normal",
      style: "",
    });
    parts.push({
      kind: "rich",
      doc: {
        root: {
          type: "root",
          children: [
            {
              type: "list",
              version: 1,
              listType: "check",
              start: 1,
              tag: "ul",
              direction: null,
              format: "",
              indent: 0,
              children: checklist.map((item, index) => ({
                type: "listitem",
                version: 1,
                value: index + 1,
                checked: item.done,
                direction: null,
                format: "",
                indent: 0,
                children: [words(item.text)],
              })),
            },
          ],
        },
      },
    });
  }

  const progress = summary.progress;
  if (progress?.total) {
    parts.push({
      kind: "progress",
      value: progress.done,
      max: progress.total,
      label: say("done"),
      caption: progress.done + "/" + progress.total,
    });
  }

  // Its facts as its card shows them: who has it and when on lines of their
  // own, then a badge for each of the rest, each of its tags a badge of its
  // own and a priority toned as the card tones it.
  const lines = [];
  const badges = [];
  for (const field of summary.fields || []) {
    const label = field.label || say("field." + field.key) || field.key;
    const key = String(field.key || "");
    const person = key === "assignees" || key === "author" || key.startsWith("rsvp.");
    if (field.type === "names") {
      (person ? lines : badges).push({ label, value: field.value });
    } else if (field.type === "date" || field.type === "day" || person) {
      const value = cell(field.type, field.value, field.key);
      lines.push({
        label,
        value:
          field.late && value && typeof value === "object" ? { ...value, tone: "negative" } : value,
      });
    } else {
      const value = cell(field.type, field.value, field.key);
      const tone = key === "priority" ? priorityTones[field.value] : undefined;
      badges.push({ label, value: tone ? { value, tone } : value });
    }
  }
  if (lines.length || badges.length) parts.push({ kind: "facts", lines, badges });

  if (summary.board?.length) {
    parts.push({
      kind: "board",
      columns: summary.board.map((column) => ({
        label: column.label,
        cards: column.cards.map(card),
        total: column.total,
      })),
    });
  }

  if (summary.entries) {
    parts.push({
      kind: "list",
      items: summary.entries.items.map(card),
      total: summary.entries.total,
    });
  }

  for (const table of summary.tables || []) {
    if (table.title) parts.push({ kind: "text", variant: "body", text: table.title });
    const keys = table.columns.map((_column, index) => "c" + index);
    parts.push({
      kind: "table",
      columns: table.columns.map((column, index) => ({
        key: keys[index],
        label: column.name,
        align: column.type === "number" ? "end" : undefined,
      })),
      rows: table.rows.map((row) => {
        const out = {};
        table.columns.forEach((column, index) => {
          // An empty cell of a sheet stays empty.
          out[keys[index]] = cell(column.type, row[index]) ?? "";
        });
        return out;
      }),
    });
    if (table.truncated) parts.push(caption(say("truncated"), "muted"));
  }

  // A choice's options and how many picked each, a table to each question;
  // every other question, how many answered it, in one table after them.
  const answers = summary.answers || [];
  const counted = [];
  for (const answer of answers) {
    if (!answer.options) {
      counted.push({ question: answer.question, answered: answer.answered ?? null });
      continue;
    }
    parts.push({
      kind: "table",
      columns: [
        { key: "option", label: answer.question },
        {
          key: "count",
          label:
            typeof answer.answered === "number" ? say("answered") + ": " + answer.answered : "",
          align: "end",
        },
      ],
      rows: answer.options.map((option) => ({
        option: option.label,
        count: option.count ?? null,
      })),
    });
  }
  if (counted.length) {
    parts.push({
      kind: "table",
      columns: [
        { key: "question", label: say("question") },
        { key: "answered", label: say("answered"), align: "end" },
      ],
      rows: counted,
    });
  }

  return {
    v: 4,
    scene: { kind: "stack", direction: "column", gap: "sm", scroll: true, children: parts },
  };
}
