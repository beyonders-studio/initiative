/**
 * The Edit tab: the form's own builder. Its sections and their questions,
 * each written, given a kind of answer and options, marked required, moved,
 * copied or taken away; a section shown only on certain answers to an
 * earlier choice; and the settings for how the form takes its answers.
 *
 * Everything here lands in the draft, which is saved as it is written.
 * Publish numbers it and makes it the version people fill in; Discard
 * changes goes back to the version as published.
 */

import { closestCenter, DndContext, type DragEndEvent } from "@dnd-kit/core";
import {
  arrayMove,
  SortableContext,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Copy, GripVertical, Plus, Send, Trash2, Undo2 } from "lucide-react";
import { type ReactNode, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type CurrencyCode,
  FormAnswersPer,
  type FormRead,
  type FormVersionRead,
  MetadataType,
  type PropertyOption,
} from "@/api/generated/initiativeAPI.schemas";
import {
  useDiscardFormDraft,
  useFormVersion,
  usePublishForm,
  useUpdateForm,
} from "@/hooks/useForms";
import {
  choicesBefore,
  type DraftQuestion,
  type DraftSection,
  draftOf,
  duplicateQuestion,
  isChoice,
  newOptionValue,
  newQuestion,
  newSection,
  offeredOptions,
  QUESTION_LENGTH,
  questionTypes,
} from "@/lib/forms";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { Checkbox } from "@/ui/checkbox";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { cn } from "@/ui/lib/utils";
import { CounterSettingsFields } from "@/ui/properties/CounterSettingsFields";
import { CurrencySelect, useDefaultCurrency } from "@/ui/properties/CurrencySelect";
import { iconForPropertyType } from "@/ui/properties/propertyTypeIcons";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";
import { RowActionsMenu } from "@/ui/row-actions-menu";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";
import { Textarea } from "@/ui/textarea";

import { useFormDraftEditor } from "./useFormDraftEditor";

type BuilderProps = { communityId: number; form: FormRead };

/** The draft, or the current version until the first edit makes one. */
export const FormBuilder = ({ communityId, form }: BuilderProps) => {
  const versionId = form.draft_version_id ?? form.current_version_id;
  const versionQuery = useFormVersion(communityId, form.id, versionId);
  if (versionQuery.isLoading) return <Skeleton className="h-64 w-full" />;
  if (versionQuery.isError) return <StatusMessage onRetry={() => void versionQuery.refetch()} />;
  return <Builder communityId={communityId} form={form} version={versionQuery.data ?? null} />;
};

/** A list reordered by a drag that ended over another of its items. */
const moved = <T,>(items: T[], keyOf: (item: T) => string, { active, over }: DragEndEvent) => {
  if (!over || active.id === over.id) return null;
  const from = items.findIndex((item) => keyOf(item) === active.id);
  const to = items.findIndex((item) => keyOf(item) === over.id);
  return from === -1 || to === -1 ? null : arrayMove(items, from, to);
};

const Builder = ({
  communityId,
  form,
  version,
}: BuilderProps & { version: FormVersionRead | null }) => {
  const { t } = useTranslation(["forms", "common"]);
  const stored = useMemo(() => draftOf(version?.sections ?? []), [version]);
  const editor = useFormDraftEditor(communityId, form.id, stored);
  const { sections, change } = editor;
  const sensors = useDragSensors({ keyboard: true });
  const [publishing, setPublishing] = useState(false);
  const [discarding, setDiscarding] = useState(false);
  const discard = useDiscardFormDraft(communityId, form.id, {
    onSuccess: () => {
      editor.reset();
      setDiscarding(false);
      toast.success(t("builder.discarded"));
    },
  });

  const questionCount = sections.reduce((count, section) => count + section.questions.length, 0);
  // A draft the server holds, or one on its way there: a Publish empties the
  // draft, so what was edited before it is no longer a change.
  const hasChanges =
    form.draft_version_id !== null || editor.status === "unsaved" || editor.status === "saving";
  const canDiscard = form.current_version_id !== null && hasChanges;
  const canPublish =
    hasChanges && questionCount > 0 && editor.problem === null && editor.status !== "failed";

  const setSection = (index: number, next: DraftSection) =>
    change(sections.map((section, i) => (i === index ? next : section)));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <DraftState editor={editor} />
        <div className="flex flex-wrap gap-2">
          {canDiscard ? (
            <Button type="button" variant="outline" onClick={() => setDiscarding(true)}>
              <Undo2 className="h-4 w-4" />
              {t("builder.discard")}
            </Button>
          ) : null}
          <Button type="button" onClick={() => setPublishing(true)} disabled={!canPublish}>
            <Send className="h-4 w-4" />
            {t("publish.action")}
          </Button>
        </div>
      </div>

      <FormSettingsCard form={form} />

      {sections.length === 0 ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("builder.emptyTitle")}</CardTitle>
            <CardDescription>{t("builder.emptyBody")}</CardDescription>
          </CardHeader>
          <CardContent>
            <Button type="button" onClick={() => change([newSection()])}>
              <Plus className="h-4 w-4" />
              {t("builder.addQuestion")}
            </Button>
          </CardContent>
        </Card>
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragEnd={(event) => {
            const next = moved(sections, (section) => section.key, event);
            if (next) change(next);
          }}
        >
          <SortableContext
            items={sections.map((section) => section.key)}
            strategy={verticalListSortingStrategy}
          >
            <div className="space-y-4">
              {sections.map((section, index) => (
                <SectionEditor
                  key={section.key}
                  form={form}
                  sections={sections}
                  index={index}
                  onChange={(next) => setSection(index, next)}
                  onRemove={
                    sections.length > 1
                      ? () => change(sections.filter((_, i) => i !== index))
                      : undefined
                  }
                />
              ))}
            </div>
          </SortableContext>
        </DndContext>
      )}

      {sections.length > 0 ? (
        <Button type="button" variant="outline" onClick={() => change([...sections, newSection()])}>
          <Plus className="h-4 w-4" />
          {t("builder.addSection")}
        </Button>
      ) : null}

      <PublishDialog
        open={publishing}
        onOpenChange={setPublishing}
        communityId={communityId}
        form={form}
        flush={editor.flush}
      />
      <ConfirmDialog
        open={discarding}
        onOpenChange={setDiscarding}
        title={t("builder.discardTitle")}
        description={t("builder.discardDescription", {
          number: form.current_version_number ?? "",
        })}
        confirmLabel={t("builder.discard")}
        destructive
        isLoading={discard.isPending}
        onConfirm={() => {
          // What is waiting is dropped, and a save already on its way lands
          // first, so the draft it makes is the one thrown away.
          editor.reset();
          void editor.flush().then(() => discard.mutate());
        }}
      />
    </div>
  );
};

/** Whether what is on screen is saved, quietly: a line, not a banner. */
const DraftState = ({ editor }: { editor: ReturnType<typeof useFormDraftEditor> }) => {
  const { t } = useTranslation("forms");
  const text = editor.problem
    ? t(`builder.problem.${editor.problem}`)
    : editor.status === "saving"
      ? t("builder.saving")
      : editor.status === "failed"
        ? t("builder.notSaved")
        : editor.status === "unsaved"
          ? t("builder.unsaved")
          : editor.dirty
            ? t("builder.saved")
            : null;
  return (
    <p className="text-muted-foreground text-sm" aria-live="polite">
      {text}
    </p>
  );
};

/** How the form takes its answers, and the introduction above its questions.
 *  Each is saved as it is set; the introduction once it is left. */
const FormSettingsCard = ({ form }: { form: FormRead }) => {
  const { t } = useTranslation("forms");
  const id = useId();
  const update = useUpdateForm(form.id);
  const [description, setDescription] = useState(form.description);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t("settings.title")}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-6">
        <Field label={t("settings.introduction")} hint={t("settings.introductionHint")}>
          <Textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            onBlur={() => {
              if (description.trim() !== form.description) {
                update.mutate({ description: description.trim() });
              }
            }}
            placeholder={t("descriptionPlaceholder")}
            rows={3}
            maxLength={10_000}
          />
        </Field>

        <fieldset className="space-y-3">
          <legend className="font-medium text-sm">{t("settings.answers.label")}</legend>
          <RadioGroup
            value={form.answers_per}
            onValueChange={(value) => update.mutate({ answers_per: value as FormAnswersPer })}
            className="gap-3"
          >
            {Object.values(FormAnswersPer).map((choice) => (
              <div key={choice} className="flex items-start gap-3">
                <RadioGroupItem id={`${id}-${choice}`} value={choice} className="mt-1" />
                <div className="space-y-0.5">
                  <Label htmlFor={`${id}-${choice}`}>{t(`settings.answers.${choice}.label`)}</Label>
                  <p className="text-muted-foreground text-xs">
                    {t(`settings.answers.${choice}.help`)}
                  </p>
                </div>
              </div>
            ))}
          </RadioGroup>
        </fieldset>

        <SettingSwitch
          id={`${id}-one`}
          label={t("settings.onePerPerson.label")}
          help={t("settings.onePerPerson.help")}
          checked={form.one_per_person}
          onChange={(on) => update.mutate({ one_per_person: on })}
        />
        <SettingSwitch
          id={`${id}-edit`}
          label={t("settings.editAfterSubmit.label")}
          help={t("settings.editAfterSubmit.help")}
          checked={form.edit_after_submit}
          onChange={(on) => update.mutate({ edit_after_submit: on })}
        />
      </CardContent>
    </Card>
  );
};

const SettingSwitch = ({
  id,
  label,
  help,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  help: string;
  checked: boolean;
  onChange: (on: boolean) => void;
}) => (
  <div className="flex items-start justify-between gap-4">
    <div className="space-y-0.5">
      <Label htmlFor={id}>{label}</Label>
      <p className="text-muted-foreground text-xs">{help}</p>
    </div>
    <Switch id={id} checked={checked} onCheckedChange={onChange} />
  </div>
);

/** The handle a section or a question is dragged by. */
const DragHandle = ({
  label,
  sortable,
}: {
  label: string;
  sortable: Pick<ReturnType<typeof useSortable>, "attributes" | "listeners">;
}) => (
  <button
    type="button"
    className="mt-2 shrink-0 cursor-grab text-muted-foreground hover:text-foreground"
    aria-label={label}
    {...sortable.attributes}
    {...sortable.listeners}
  >
    <GripVertical className="h-4 w-4" />
  </button>
);

/** One section: its title and description, what shows it, and its
 *  questions in order. */
const SectionEditor = ({
  form,
  sections,
  index,
  onChange,
  onRemove,
}: {
  form: FormRead;
  sections: DraftSection[];
  index: number;
  onChange: (next: DraftSection) => void;
  /** Left out for the only section. */
  onRemove?: () => void;
}) => {
  const { t } = useTranslation("forms");
  const section = sections[index];
  const sortable = useSortable({ id: section.key });
  const sensors = useDragSensors({ keyboard: true });
  const name = section.title || t("builder.sectionNumber", { number: index + 1 });
  const setQuestion = (at: number, next: DraftQuestion) =>
    onChange({
      ...section,
      questions: section.questions.map((question, i) => (i === at ? next : question)),
    });

  return (
    <Card
      ref={sortable.setNodeRef}
      style={{
        transform: CSS.Transform.toString(sortable.transform),
        transition: sortable.transition,
      }}
      className={cn(sortable.isDragging && "opacity-80 shadow-md")}
    >
      <CardHeader className="space-y-3">
        <div className="flex items-start gap-2">
          <DragHandle label={t("builder.moveSection", { name })} sortable={sortable} />
          <div className="min-w-0 flex-1 space-y-2">
            <Input
              value={section.title}
              onChange={(event) => onChange({ ...section, title: event.target.value })}
              placeholder={t("builder.sectionTitlePlaceholder")}
              aria-label={t("builder.sectionTitle")}
              maxLength={255}
              className="font-medium"
            />
            <Textarea
              value={section.description}
              onChange={(event) => onChange({ ...section, description: event.target.value })}
              placeholder={t("builder.sectionDescriptionPlaceholder")}
              aria-label={t("builder.sectionDescription")}
              rows={2}
              maxLength={10_000}
            />
          </div>
          <RowActionsMenu subject={name}>
            {onRemove ? (
              <DropdownMenuItem onSelect={onRemove} className="text-destructive">
                <Trash2 className="h-4 w-4" />
                {t("builder.deleteSection")}
              </DropdownMenuItem>
            ) : null}
          </RowActionsMenu>
        </div>
        {index > 0 ? (
          <ShowWhenEditor
            section={section}
            choices={choicesBefore(sections, index)}
            onChange={(show_when) => onChange({ ...section, show_when })}
          />
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3">
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragEnd={(event) => {
            const next = moved(section.questions, (question) => question.key, event);
            if (next) onChange({ ...section, questions: next });
          }}
        >
          <SortableContext
            items={section.questions.map((question) => question.key)}
            strategy={verticalListSortingStrategy}
          >
            {section.questions.map((question, at) => (
              <QuestionEditor
                key={question.key}
                question={question}
                initiativeId={form.initiative_id}
                onChange={(next) => setQuestion(at, next)}
                onDuplicate={() =>
                  onChange({
                    ...section,
                    questions: [
                      ...section.questions.slice(0, at + 1),
                      duplicateQuestion(question),
                      ...section.questions.slice(at + 1),
                    ],
                  })
                }
                onRemove={() =>
                  onChange({ ...section, questions: section.questions.filter((_, i) => i !== at) })
                }
              />
            ))}
          </SortableContext>
        </DndContext>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onChange({ ...section, questions: [...section.questions, newQuestion()] })}
        >
          <Plus className="h-4 w-4" />
          {t("builder.addQuestion")}
        </Button>
      </CardContent>
    </Card>
  );
};

/** "Show this section when": a choice question before it, and the options
 *  of it that show the section. Always shown unless one is picked. */
const ShowWhenEditor = ({
  section,
  choices,
  onChange,
}: {
  section: DraftSection;
  choices: DraftQuestion[];
  onChange: (next: DraftSection["show_when"]) => void;
}) => {
  const { t } = useTranslation("forms");
  const id = useId();
  if (choices.length === 0) return null;
  const show = section.show_when;
  const question = choices.find((choice) => choice.key === show?.question) ?? null;
  const ALWAYS = "always";

  return (
    <div className="space-y-3 rounded-md border border-dashed p-3">
      <Field label={t("builder.showWhen.label")} id={`${id}-question`}>
        <Select
          value={question?.key ?? ALWAYS}
          onValueChange={(value) =>
            onChange(value === ALWAYS ? null : { question: value, options: [] })
          }
        >
          <SelectTrigger id={`${id}-question`}>
            <span className="truncate">
              {question ? question.definition.name : t("builder.showWhen.always")}
            </span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALWAYS}>{t("builder.showWhen.always")}</SelectItem>
            {choices.map((choice) => (
              <SelectItem key={choice.key} value={choice.key}>
                {choice.definition.name || t("builder.untitled")}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      {question && show ? (
        <fieldset className="space-y-2">
          <legend className="text-muted-foreground text-xs">{t("builder.showWhen.options")}</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {offeredOptions(question.definition).map((option) => {
              const optionId = `${id}-${option.value}`;
              return (
                <div key={option.value} className="flex items-center gap-2">
                  <Checkbox
                    id={optionId}
                    checked={show.options.includes(option.value)}
                    onCheckedChange={(checked) =>
                      onChange({
                        ...show,
                        options:
                          checked === true
                            ? [...show.options, option.value]
                            : show.options.filter((value) => value !== option.value),
                      })
                    }
                  />
                  <Label htmlFor={optionId} className="font-normal">
                    {option.label}
                  </Label>
                </div>
              );
            })}
          </div>
        </fieldset>
      ) : null}
    </div>
  );
};

/** One question: what it asks, the kind of answer, its options or settings,
 *  its help, and whether it must be answered. */
const QuestionEditor = ({
  question,
  initiativeId,
  onChange,
  onDuplicate,
  onRemove,
}: {
  question: DraftQuestion;
  initiativeId: number | null;
  onChange: (next: DraftQuestion) => void;
  onDuplicate: () => void;
  onRemove: () => void;
}) => {
  const { t } = useTranslation(["forms", "properties"]);
  const id = useId();
  const sortable = useSortable({ id: question.key });
  const defaultCurrency = useDefaultCurrency();
  const { definition } = question;
  const name = definition.name || t("builder.untitled");
  const TypeIcon = iconForPropertyType(definition.type);
  const setDefinition = (patch: Partial<DraftQuestion["definition"]>) =>
    onChange({ ...question, definition: { ...definition, ...patch } });

  const setType = (type: MetadataType) =>
    setDefinition({
      type,
      // A choice keeps the options it had, or starts with one to fill in.
      options: isChoice(type)
        ? definition.options?.length
          ? definition.options
          : [{ value: newOptionValue(), label: "" }]
        : null,
      currency: type === MetadataType.currency ? (definition.currency ?? defaultCurrency) : null,
      counter: type === MetadataType.counter ? (definition.counter ?? {}) : null,
    });

  return (
    <div
      ref={sortable.setNodeRef}
      style={{
        transform: CSS.Transform.toString(sortable.transform),
        transition: sortable.transition,
      }}
      className={cn(
        "space-y-3 rounded-md border bg-background p-3",
        sortable.isDragging && "opacity-80 shadow-sm"
      )}
    >
      <div className="flex items-start gap-2">
        <DragHandle label={t("builder.moveQuestion", { name })} sortable={sortable} />
        <div className="grid min-w-0 flex-1 grid-cols-pair gap-3">
          <Field label={t("builder.question")}>
            <Input
              value={definition.name}
              onChange={(event) => setDefinition({ name: event.target.value })}
              placeholder={t("builder.questionPlaceholder")}
              maxLength={QUESTION_LENGTH}
            />
          </Field>
          <Field label={t("builder.type")} id={`${id}-type`}>
            <Select
              value={definition.type}
              onValueChange={(value) => setType(value as MetadataType)}
            >
              <SelectTrigger id={`${id}-type`}>
                <span className="flex min-w-0 items-center gap-2">
                  <TypeIcon className="h-4 w-4 shrink-0" />
                  <span className="truncate">{t(`properties:types.${definition.type}`)}</span>
                </span>
              </SelectTrigger>
              <SelectContent>
                {questionTypes(initiativeId).map((type) => {
                  const Icon = iconForPropertyType(type);
                  const label = t(`properties:types.${type}`);
                  return (
                    <SelectItem key={type} value={type} textValue={label}>
                      <span className="flex items-center gap-2">
                        <Icon className="h-4 w-4 shrink-0" />
                        {label}
                      </span>
                    </SelectItem>
                  );
                })}
              </SelectContent>
            </Select>
          </Field>
        </div>
        <RowActionsMenu subject={name}>
          <DropdownMenuItem onSelect={onDuplicate}>
            <Copy className="h-4 w-4" />
            {t("builder.duplicate")}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={onRemove} className="text-destructive">
            <Trash2 className="h-4 w-4" />
            {t("builder.delete")}
          </DropdownMenuItem>
        </RowActionsMenu>
      </div>

      {isChoice(definition.type) ? (
        <OptionsEditor
          options={definition.options ?? []}
          onChange={(options) => setDefinition({ options })}
        />
      ) : null}
      {definition.type === MetadataType.currency ? (
        <Field label={t("properties:currency.label")}>
          <CurrencySelect
            value={(definition.currency ?? defaultCurrency) as CurrencyCode}
            onChange={(currency) => setDefinition({ currency })}
          />
        </Field>
      ) : null}
      {definition.type === MetadataType.counter ? (
        <CounterSettingsFields
          value={definition.counter ?? {}}
          onChange={(counter) => setDefinition({ counter })}
        />
      ) : null}

      <Field label={t("builder.help")}>
        <Input
          value={question.help}
          onChange={(event) => onChange({ ...question, help: event.target.value })}
          placeholder={t("builder.helpPlaceholder")}
          maxLength={2000}
        />
      </Field>
      <div className="flex items-center gap-2">
        <Switch
          id={`${id}-required`}
          checked={question.required}
          onCheckedChange={(required) => onChange({ ...question, required })}
        />
        <Label htmlFor={`${id}-required`}>{t("builder.required")}</Label>
      </div>
    </div>
  );
};

/** A choice question's options, each a label to write, in order. */
const OptionsEditor = ({
  options,
  onChange,
}: {
  options: PropertyOption[];
  onChange: (options: PropertyOption[]) => void;
}): ReactNode => {
  const { t } = useTranslation("properties");
  return (
    <fieldset className="space-y-2">
      <legend className="font-medium text-sm">{t("manager.optionsLabel")}</legend>
      <ul className="space-y-2">
        {options.map((option, index) => (
          <li key={option.value} className="flex items-center gap-2">
            <Input
              value={option.label}
              onChange={(event) =>
                onChange(
                  options.map((each, i) =>
                    i === index ? { ...each, label: event.target.value } : each
                  )
                )
              }
              placeholder={t("picker.optionLabelPlaceholder")}
              aria-label={t("picker.optionLabelPlaceholder")}
              maxLength={100}
              className="h-8 flex-1"
            />
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={() => onChange(options.filter((_, i) => i !== index))}
              aria-label={t("picker.removeOption")}
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </li>
        ))}
      </ul>
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => onChange([...options, { value: newOptionValue(), label: "" }])}
      >
        <Plus className="h-4 w-4" />
        {t("picker.addOption")}
      </Button>
    </fieldset>
  );
};

/** "Publish version N": numbers the draft and makes it the version people
 *  fill in, asking again of earlier respondents where the writer says. */
const PublishDialog = ({
  open,
  onOpenChange,
  communityId,
  form,
  flush,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  communityId: number;
  form: FormRead;
  flush: () => Promise<boolean>;
}) => {
  const { t } = useTranslation("forms");
  const id = useId();
  const [askAgain, setAskAgain] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const number = (form.current_version_number ?? 0) + 1;
  const publish = usePublishForm(communityId, form.id, {
    onSuccess: (published) => {
      toast.success(t("publish.done", { number: published.version_number ?? number }));
      setAskAgain(false);
      onOpenChange(false);
    },
  });

  const submit = async () => {
    setWaiting(true);
    let saved: boolean;
    try {
      saved = await flush();
    } finally {
      setWaiting(false);
    }
    // A save that failed said so; publishing now would number the draft
    // without it.
    if (saved) publish.mutate({ ask_again: askAgain });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("publish.title", { number })}</DialogTitle>
          <DialogDescription>{t("publish.description")}</DialogDescription>
        </DialogHeader>
        {form.current_version_id !== null ? (
          <div className="flex items-start gap-3">
            <Checkbox
              id={`${id}-again`}
              checked={askAgain}
              onCheckedChange={(checked) => setAskAgain(checked === true)}
              className="mt-0.5"
            />
            <div className="space-y-0.5">
              <Label htmlFor={`${id}-again`}>{t("publish.askAgain")}</Label>
              <p className="text-muted-foreground text-xs">{t("publish.askAgainHelp")}</p>
            </div>
          </div>
        ) : null}
        <DialogFooter
          submitLabel={t("publish.confirm")}
          pendingLabel={t("publish.publishing")}
          pending={waiting || publish.isPending}
          onSubmit={() => void submit()}
        />
      </DialogContent>
    </Dialog>
  );
};
