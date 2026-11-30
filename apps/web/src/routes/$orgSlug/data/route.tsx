import { Icon } from "~/components/icon";
import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { createFileRoute, Outlet, useNavigate, useParams } from "@tanstack/react-router";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "~/components/button";
import { Callout, DialogError } from "~/components/callout";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "~/components/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "~/components/dropdown-menu";
import { Input } from "~/components/input";
import { Rail, useShowArchived } from "~/components/rail";
import { formatBytes } from "~/lib/format";
import {
  customColumnsFromHeaders,
  customColumnsPayload,
  FIELD_TYPE_HELP,
  FIELD_TYPE_OPTIONS,
  inspectTabularColumns,
  type CustomColumnMapping,
} from "~/lib/custom-fields";
import {
  cleanSources,
  fileFormatError,
  findImporter,
  parseUploadSource,
  sourceHelp,
  sourcesComplete,
  updateHint,
  type ImporterSpec,
} from "~/lib/importers";
import { datasetsListQuery } from "~/lib/queries/datasets";
import { importersQuery } from "~/lib/queries/importers";
import { type SourceUpload, type SourceUploads, useSourceUploads } from "~/lib/source-uploads";
import { useDeferredRadioDropdown } from "~/lib/use-deferred-radio-dropdown";
import { useDialogMutation } from "~/lib/use-dialog-mutation";
import { useFadeOnce } from "~/lib/use-fade-once";
import { cn } from "~/lib/utils";
import { client } from "~/rpc/client";
import type { CustomFieldType } from "@turf-tools/db/schema";

export const Route = createFileRoute("/$orgSlug/data")({
  loader: ({ context: { queryClient } }) =>
    Promise.all([
      queryClient.fetchQuery(datasetsListQuery()),
      queryClient.fetchQuery(importersQuery()),
    ]),
  component: DataLayout,
});

function DataLayout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { orgSlug } = Route.useParams();
  const params = useParams({ strict: false }) as { datasetId?: string };
  const activeDatasetId = params.datasetId ?? null;
  const shouldFade = useFadeOnce("/data");

  const { data: versionRows } = useSuspenseQuery({
    ...datasetsListQuery(),
    // Poll while any version is importing so rows advance to Ready on their own.
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "importing") ? 3000 : false),
  });

  // One rail entry per dataset; the list endpoint returns flat version rows
  // (already name-sorted). "Archived" is derived, not stored: a dataset
  // with no unarchived versions has nothing to activate or show, so it
  // hides behind the footer toggle until a version is unarchived (or a
  // new one imported).
  const datasets = useMemo(() => {
    const byId = new Map<
      string,
      { datasetId: string; name: string; isActive: boolean; allArchived: boolean }
    >();
    for (const r of versionRows) {
      const g = byId.get(r.datasetId) ?? {
        datasetId: r.datasetId,
        name: r.name,
        isActive: false,
        allArchived: true,
      };
      g.isActive ||= r.isActive;
      g.allArchived &&= r.isArchived;
      byId.set(r.datasetId, g);
    }
    return [...byId.values()];
  }, [versionRows]);
  const archivedCount = datasets.filter((d) => d.allArchived).length;
  const [showArchived, setShowArchived] = useShowArchived(archivedCount);
  const visibleDatasets = showArchived ? datasets : datasets.filter((d) => !d.allArchived);

  const goToDataset = (datasetId: string) =>
    navigate({ to: "/$orgSlug/data/$datasetId", params: { orgSlug, datasetId } });

  const [createOpen, setCreateOpen] = useState(false);

  const renameDataset = useDatasetRename();
  const activeDataset = datasets.find((d) => d.datasetId === activeDatasetId) ?? null;

  return (
    <div className={cn("flex h-[calc(100vh-3.5rem)]", shouldFade)}>
      <Rail
        footer={
          archivedCount > 0 ? (
            <Rail.ShowArchived
              show={showArchived}
              onToggle={(next) => {
                setShowArchived(next);
                // Hiding archived while one is selected would leave the page
                // on a dataset absent from the rail — exit to the index.
                if (!next && activeDataset?.allArchived)
                  void navigate({ to: "/$orgSlug/data", params: { orgSlug } });
              }}
            />
          ) : null
        }
      >
        {visibleDatasets.map((d) => (
          <Rail.Item
            key={d.datasetId}
            label={d.name}
            active={d.datasetId === activeDatasetId}
            trailing={
              d.isActive ? (
                <Icon name="check" className="ml-2 size-4 shrink-0 [stroke-width:2.25]" />
              ) : d.allArchived ? (
                <Icon name="archive" className="ml-2 size-4 shrink-0" />
              ) : undefined
            }
            onSelect={() => void goToDataset(d.datasetId)}
            onRename={renameDataset.open}
          />
        ))}
        <Rail.New label="Import dataset" onClick={() => setCreateOpen(true)} />
      </Rail>

      <RenameDatasetDialog
        open={renameDataset.isOpen}
        onOpenChange={renameDataset.onOpenChange}
        currentName={activeDataset?.name ?? ""}
        pending={renameDataset.isPending}
        error={renameDataset.error}
        onSubmit={(name) => {
          if (!activeDatasetId) return;
          renameDataset.mutate({ datasetId: activeDatasetId, name });
        }}
      />

      <CreateDatasetDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        takenNames={datasets.map((d) => d.name)}
        onCreated={(datasetId) => {
          void queryClient.invalidateQueries({ queryKey: ["datasets"] });
          void goToDataset(datasetId);
        }}
      />

      <Outlet />
    </div>
  );
}

// Rename with the shared list-cache patch. Exported (with the dialog)
// so the dataset page's header button and the rail's double-click share
// one implementation.
export function useDatasetRename() {
  const queryClient = useQueryClient();
  return useDialogMutation({
    mutationFn: (input: { datasetId: string; name: string }) => client.datasets.rename(input),
    onSuccess: async (_data, input) => {
      // Cancel in-flight list fetches so a pre-rename response can't
      // land after the patch and clobber it.
      await queryClient.cancelQueries({ queryKey: ["datasets"] });
      queryClient.setQueryData<Awaited<ReturnType<typeof client.datasets.list>>>(
        ["datasets"],
        (old) =>
          old?.map((r) => (r.datasetId === input.datasetId ? { ...r, name: input.name } : r)) ??
          old,
      );
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}

export function RenameDatasetDialog({
  open,
  onOpenChange,
  currentName,
  pending,
  error,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  currentName: string;
  pending: boolean;
  error: string | null;
  onSubmit: (name: string) => void;
}) {
  const [name, setName] = useState(currentName);
  useEffect(() => {
    if (open) setName(currentName);
  }, [open, currentName]);
  const trimmed = name.trim();
  const dirty = trimmed !== currentName;
  const valid = trimmed.length > 0;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>Rename dataset</DialogTitle>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid || !dirty || pending) return;
            onSubmit(trimmed);
          }}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5 mt-3">
            <Input value={name} onChange={(e) => setName(e.target.value)} disabled={pending} />
          </div>
          <DialogError error={error} />
          <div className="mt-2 flex justify-end gap-2">
            <DialogClose render={<Button variant="outline" type="button" />}>Cancel</DialogClose>
            <Button type="submit" disabled={!valid || !dirty} loading={pending}>
              Rename
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CreateDatasetDialog({
  open,
  onOpenChange,
  takenNames,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  takenNames: ReadonlyArray<string>;
  onCreated: (datasetId: string) => void;
}) {
  const { orgSlug } = Route.useParams();
  const { data: importers } = useSuspenseQuery(importersQuery());
  const [name, setName] = useState("");
  const [importerName, setImporterName] = useState<string | null>(null);
  const [sources, setSources] = useState<Record<string, string>>({});
  const uploads = useSourceUploads(orgSlug, (key, value) => {
    setError(null);
    setSources((all) => ({ ...all, [key]: value }));
  });
  const [customColumns, setCustomColumns] = useState<CustomColumnMapping[]>([]);
  // Optional fixed slice, like type: a field of the selected importer plus the
  // values to keep, as the file's own codes in comma-separated text, parsed on
  // submit.
  const [filterColumn, setFilterColumn] = useState<string | null>(null);
  const [filterText, setFilterText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showDuplicate, setShowDuplicate] = useState(false);

  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setName("");
      setImporterName(null);
      setSources({});
      setCustomColumns([]);
      setFilterColumn(null);
      setFilterText("");
      setError(null);
      setShowDuplicate(false);
    }
  }

  const importer = importerName ? findImporter(importers, importerName) : null;
  const typeDropdown = useDeferredRadioDropdown({
    onCommit: (next) => {
      if (next === importerName) return;
      setError(null);
      setImporterName(next);
      uploads.discard();
      setSources({});
      setCustomColumns([]);
      setFilterColumn(null);
      setFilterText("");
    },
  });
  const filterField = importer?.filters.find((f) => f.column === filterColumn) ?? null;
  const parsedFilterValues = Array.from(
    new Set(
      filterText
        .split(/[,\s]+/)
        .map((t) => t.trim())
        .filter(Boolean),
    ),
  );
  const importFilter =
    filterField && parsedFilterValues.length > 0
      ? { column: filterField.column, values: parsedFilterValues }
      : null;

  const create = useMutation({
    mutationFn: () =>
      client.datasets.create({
        name: name.trim(),
        importer: importerName!,
        sources: cleanSources(sources),
        importFilter,
        customColumns: customColumns.length ? customColumnsPayload(customColumns) : null,
      }),
    onSuccess: (res) => {
      uploads.release();
      onCreated(res.datasetId);
      onOpenChange(false);
    },
    onError: (e) => setError(e.message),
  });

  const pending = create.isPending;
  // Mirrors the server's org-scoped duplicate-name check from the already-
  // loaded list — the server stays authoritative. Only surfaced on submit:
  // typing toward "Voter File 2026" passes through "Voter File", and warning
  // on a name that was never going to be submitted is noise.
  const duplicate = takenNames.some((n) => n.trim().toLowerCase() === name.trim().toLowerCase());
  const valid =
    name.trim().length > 0 &&
    importer != null &&
    sourcesComplete(importer, sources, null) &&
    !uploads.busy &&
    (filterField == null || importFilter != null);

  // Closing without importing (Cancel, Esc) drops the form's uploads.
  const handleOpenChange = (next: boolean) => {
    if (!next) uploads.discard();
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <DialogTitle>Import dataset</DialogTitle>
        <DialogDescription>
          Import a source file as a new dataset. Dataset type is fixed after creation, as are any
          optional filters. Use updates afterwards to get newer versions.
        </DialogDescription>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid || pending) return;
            if (duplicate) {
              setShowDuplicate(true);
              return;
            }
            create.mutate();
          }}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Name</label>
            <Input
              value={name}
              onChange={(e) => {
                setError(null);
                setShowDuplicate(false);
                setName(e.target.value);
              }}
              placeholder="Name of dataset..."
              disabled={pending}
            />
            {showDuplicate ? (
              <Callout tone="pending">
                You already have a dataset with this name. You can “Update” the existing dataset to
                import a newer version.
              </Callout>
            ) : null}
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Type</label>
            <DropdownMenu {...typeDropdown.menu}>
              <DropdownMenuTrigger
                disabled={pending}
                className={cn(
                  "flex w-full items-center justify-between gap-1 rounded-md border border-border bg-background px-2 py-1 text-sm",
                  "enabled:hover:bg-muted disabled:cursor-not-allowed",
                )}
              >
                <span className="truncate">{importer?.label ?? "Choose a type..."}</span>
                <Icon name="chevron-down" className="size-3.5 shrink-0" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="min-w-[var(--anchor-width)]">
                <DropdownMenuRadioGroup {...typeDropdown.radio} value={importerName ?? ""}>
                  {importers.map((imp) => (
                    <DropdownMenuRadioItem key={imp.name} value={imp.name}>
                      {imp.label}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          {importer ? (
            <>
              <SourceInputs
                orgSlug={orgSlug}
                importer={importer}
                sources={sources}
                onChange={(next) => {
                  setError(null);
                  setSources(next);
                }}
                uploads={uploads}
                customColumns={customColumns}
                onCustomColumnsChange={setCustomColumns}
                onInspectError={setError}
                disabled={pending}
              />
              {importer.filters.length > 0 ? (
                <div className="flex flex-col gap-1.5">
                  <label className="text-sm text-muted-foreground">Filter</label>
                  <div className="flex flex-wrap gap-1.5">
                    {[{ column: null, label: "None" }, ...importer.filters].map((f) => {
                      const sel = filterColumn === f.column;
                      return (
                        <button
                          type="button"
                          key={f.column ?? "none"}
                          onClick={() => {
                            setError(null);
                            setFilterColumn(f.column);
                            setFilterText("");
                          }}
                          disabled={pending}
                          className={cn(
                            "outline-none focus-visible:focus-ring",
                            "rounded-md border border-border px-2.5 py-1 text-sm disabled:cursor-not-allowed active:translate-y-px",
                            sel ? "bg-foreground/10" : "bg-background hover:bg-muted",
                          )}
                        >
                          {f.label}
                        </button>
                      );
                    })}
                  </div>
                  {filterField ? (
                    <Input
                      value={filterText}
                      onChange={(e) => {
                        setError(null);
                        setFilterText(e.target.value);
                      }}
                      placeholder="single or comma-separated"
                      disabled={pending}
                    />
                  ) : null}
                </div>
              ) : null}
            </>
          ) : null}
          {error ? <DialogError error={error} /> : null}
          <div className="mt-2 flex justify-end gap-2">
            <DialogClose render={<Button variant="outline" type="button" />}>Cancel</DialogClose>
            <Button type="submit" disabled={!valid} loading={pending}>
              Import
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// One line per file the importer reads: a link, or a file uploaded from here.
// Shared by create and the dataset page's update, where the importer is fixed.
// `base` is the version an Update builds on (null on a first import), which
// lets a source it keeps or adds to stay blank. When the importer declares
// `personColumns`, a picked people file is inspected and unmatched columns
// render as custom-field mappings (label + type), same shape as Append.
export function SourceInputs({
  orgSlug,
  importer,
  sources,
  onChange,
  uploads,
  customColumns = [],
  onCustomColumnsChange,
  onInspectError,
  disabled,
  base = null,
}: {
  orgSlug: string;
  importer: ImporterSpec;
  sources: Record<string, string>;
  onChange: (sources: Record<string, string>) => void;
  uploads: SourceUploads;
  customColumns?: CustomColumnMapping[];
  onCustomColumnsChange?: (columns: CustomColumnMapping[]) => void;
  onInspectError?: (message: string | null) => void;
  disabled: boolean;
  base?: number | null;
}) {
  // A picked file of a type the source doesn't read, explained until another
  // file or a link replaces it.
  const [rejected, setRejected] = useState<Record<string, string>>({});
  const reject = (key: string, message: string | null) =>
    setRejected(({ [key]: _, ...rest }) => (message ? { ...rest, [key]: message } : rest));
  const personColumns = importer.personColumns ?? [];
  const mapsCustom = personColumns.length > 0 && onCustomColumnsChange != null;
  // Latest pick wins: a slower inspection of an earlier pick is dropped.
  const pickRef = useRef(0);

  const clearCustom = () => onCustomColumnsChange?.([]);

  const inspectPeopleFile = (file: File | null) => {
    if (!mapsCustom) return;
    const pick = ++pickRef.current;
    if (!file) {
      clearCustom();
      return;
    }
    inspectTabularColumns(orgSlug, file)
      .then((headers) => {
        if (pick !== pickRef.current) return;
        onInspectError?.(null);
        onCustomColumnsChange(customColumnsFromHeaders(headers, personColumns, customColumns));
      })
      .catch((err: Error) => {
        if (pick !== pickRef.current) return;
        clearCustom();
        onInspectError?.(err.message);
      });
  };

  return (
    <>
      {importer.sources.map((source) => {
        const value = sources[source.key] ?? "";
        const upload = uploads.uploads[source.key];
        const uploaded = parseUploadSource(value);
        const hint = updateHint(source, base);
        const help = sourceHelp(source);
        const error = upload?.error ?? rejected[source.key];
        const clear = () => {
          void uploads.cancel(source.key);
          onChange({ ...sources, [source.key]: "" });
          if (mapsCustom) inspectPeopleFile(null);
        };
        return (
          <div key={source.key} className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">
              {source.label}
              {source.required && hint == null ? null : (
                <span className="text-muted-foreground"> (optional)</span>
              )}
            </label>
            <div className="flex gap-1.5">
              {upload ? (
                <UploadProgress upload={upload} />
              ) : uploaded ? (
                <SourceBox>
                  <FileIcon />
                  <span className="truncate">{uploaded.filename}</span>
                </SourceBox>
              ) : (
                <Input
                  value={value}
                  onChange={(e) => {
                    reject(source.key, null);
                    onChange({ ...sources, [source.key]: e.target.value });
                  }}
                  placeholder="https://..."
                  disabled={disabled}
                />
              )}
              {upload?.error && upload.canRetry ? (
                <Button
                  type="button"
                  variant="outline"
                  size="icon-lg"
                  aria-label="Retry upload"
                  onClick={() => uploads.retry(source.key)}
                >
                  <Icon name="rotate-cw" className="size-3.5" />
                </Button>
              ) : null}
              {upload || uploaded ? (
                <Button
                  type="button"
                  variant="outline"
                  size="icon-lg"
                  aria-label={upload && !upload.error ? "Cancel upload" : "Remove file"}
                  disabled={disabled}
                  onClick={clear}
                >
                  <Icon name="x" className="size-3.5" />
                </Button>
              ) : (
                <UploadButton
                  accept={source.formats.join(",")}
                  disabled={disabled}
                  onPick={(file) => {
                    const message = fileFormatError(source, file.name);
                    reject(source.key, message);
                    if (message) return;
                    onChange({ ...sources, [source.key]: "" });
                    uploads.start(source.key, file);
                    // Generic CSV has one people source; inspect that file for extras.
                    if (mapsCustom) inspectPeopleFile(file);
                  }}
                />
              )}
            </div>
            {error ? (
              <DialogError error={error} />
            ) : (
              <span className="text-sm text-muted-foreground italic">
                {hint ? `${help}, ${hint}` : help}
                {source.example ? (
                  <>
                    {" · "}
                    <a
                      href={`/api/web/${orgSlug}/importer-example?importer=${encodeURIComponent(importer.name)}&source=${encodeURIComponent(source.key)}`}
                      className="text-foreground underline-offset-2 hover:underline not-italic"
                    >
                      Download example
                    </a>
                  </>
                ) : null}
              </span>
            )}
          </div>
        );
      })}
      {mapsCustom && customColumns.length > 0 ? (
        <CustomColumnsMapper
          columns={customColumns}
          onChange={onCustomColumnsChange}
          disabled={disabled}
        />
      ) : null}
    </>
  );
}

function CustomColumnsMapper({
  columns,
  onChange,
  disabled,
}: {
  columns: CustomColumnMapping[];
  onChange: (columns: CustomColumnMapping[]) => void;
  disabled: boolean;
}) {
  const update = (index: number, patch: Partial<CustomColumnMapping>) => {
    onChange(columns.map((c, i) => (i === index ? { ...c, ...patch } : c)));
  };
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-0.5">
        <label className="text-sm font-medium">Custom columns</label>
        <span className="text-sm text-muted-foreground italic">
          Columns that don&apos;t match Person fields become custom fields. Set a name and type for
          each, like Append.
        </span>
      </div>
      {columns.map((col, i) => (
        <div
          key={col.sourceColumn}
          className="flex flex-col gap-2 rounded-md border border-border p-3"
        >
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Source name</label>
            <span className="w-fit max-w-full truncate rounded-md bg-muted px-2.5 py-1 text-sm">
              {col.sourceHeader}
            </span>
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Field name</label>
            <Input
              value={col.label}
              onChange={(e) => update(i, { label: e.target.value })}
              placeholder={col.sourceHeader}
              disabled={disabled}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Type</label>
            <ChoiceButtons
              options={FIELD_TYPE_OPTIONS}
              value={col.fieldType}
              onChange={(fieldType: CustomFieldType) => update(i, { fieldType })}
              disabled={disabled}
            />
            <span className="text-sm text-muted-foreground italic">
              {FIELD_TYPE_HELP[col.fieldType]}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

function ChoiceButtons<T extends string>({
  options,
  value,
  onChange,
  disabled,
}: {
  options: ReadonlyArray<{ value: T; label: string }>;
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <button
          type="button"
          key={o.value}
          onClick={() => onChange(o.value)}
          disabled={disabled}
          className={cn(
            "rounded-md border border-border px-2.5 py-1 text-sm disabled:cursor-not-allowed enabled:active:translate-y-px",
            value === o.value ? "bg-foreground/10" : "bg-background enabled:hover:bg-muted",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// A box the height of an input, holding a file in place of a link.
function SourceBox({ children }: { children: ReactNode }) {
  return (
    <div
      className={cn(
        "relative flex h-9 min-w-0 flex-1 items-center gap-2 overflow-hidden",
        "rounded-md border border-border bg-card px-3 text-sm",
      )}
    >
      {children}
    </div>
  );
}

function FileIcon() {
  return <Icon name="file-text" className="size-3.5 shrink-0 text-muted-foreground" />;
}

// A file on its way up: the row a finished upload shows, with what's sent as a
// thin bar along its bottom edge.
function UploadProgress({ upload }: { upload: SourceUpload }) {
  const { file, sent, offline, error } = upload;
  const percent = file.size > 0 ? Math.floor((sent / file.size) * 100) : 100;
  return (
    <SourceBox>
      <div
        className="absolute bottom-0 left-0 h-0.5 bg-foreground/40"
        style={{ width: `${percent}%` }}
      />
      <FileIcon />
      <span className="truncate">{file.name}</span>
      <span className="ml-auto shrink-0 text-muted-foreground tabular-nums">
        {offline && !error ? "Offline at " : null}
        {percent}% of {formatBytes(file.size)}
      </span>
    </SourceBox>
  );
}

function UploadButton({
  accept,
  disabled,
  onPick,
}: {
  accept: string;
  disabled: boolean;
  onPick: (file: File) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        accept={accept}
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) onPick(file);
        }}
      />
      <Button
        type="button"
        variant="outline"
        size="icon-lg"
        aria-label="Upload a file"
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        <Icon name="upload" className="size-3.5" />
      </Button>
    </>
  );
}
