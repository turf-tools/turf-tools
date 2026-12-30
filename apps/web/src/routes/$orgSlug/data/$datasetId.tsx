import { Icon } from "~/components/icon";
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  useSuspenseQuery,
} from "@tanstack/react-query";
import {
  createFileRoute,
  redirect,
  useNavigate,
  type SearchSchemaInput,
} from "@tanstack/react-router";
import { useRef, useState } from "react";
import { notify } from "~/lib/notify";
import { Button } from "~/components/button";
import { Callout, DialogError } from "~/components/callout";
import {
  Dialog,
  DialogClose,
  DialogCloseX,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "~/components/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "~/components/dropdown-menu";
import { EditorHeader } from "~/components/editor-header";
import { EditorPage } from "~/components/editor-page";
import { Filter } from "~/components/filter";
import { Input } from "~/components/input";
import { Pill } from "~/components/pill";
import { Switch } from "~/components/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/table";
import { formatDateTime, formatDuration } from "~/lib/format";
import {
  builtOnLabel,
  cleanSources,
  displaySource,
  findImporter,
  importerLabel,
  importFilterLabel,
  sourcesComplete,
  updateBase,
} from "~/lib/importers";
import { useRememberSelection } from "~/lib/last-selected";
import { GRAY, GREEN, RED, YELLOW } from "~/lib/palette";
import type { CustomFieldType } from "@turf-tools/db/schema";
import {
  baseFieldsQuery,
  customFieldExamplesQuery,
  customFieldsQuery,
} from "~/lib/queries/custom-fields";
import { datasetsListQuery } from "~/lib/queries/datasets";
import { importersQuery } from "~/lib/queries/importers";
import { useSourceUploads } from "~/lib/source-uploads";
import { DEFAULT_DISPLAY_TIMEZONE } from "~/lib/timezones";
import { useDeferredRadioDropdown } from "~/lib/use-deferred-radio-dropdown";
import { cn } from "~/lib/utils";
import { client } from "~/rpc/client";
import { RenameDatasetDialog, SourceInputs, useDatasetRename } from "./route";

const STATUS_META: Record<string, { label: string; color: string }> = {
  importing: { label: "Importing", color: YELLOW },
  ready: { label: "Ready", color: GREEN },
  failed: { label: "Failed", color: RED },
};

// Display names for base (manifest) field kinds in the fields card.
const BASE_KIND_LABELS: Record<string, string> = {
  enum: "Category",
  text: "Text",
  "text-multi": "Code",
  "date-range": "Date",
  "age-range": "Age",
  "voting-history-count": "Voting history",
  "voting-history-detail": "Voting history",
  address: "Address",
  phone: "Phone",
  email: "Email",
};

const FIELD_TYPE_META: Record<CustomFieldType, string> = {
  enum: "Category",
  enum_multi: "Multi Category",
  number: "Number",
  date: "Date",
  text: "Text",
  text_multi: "Code",
};

// Help line under the Append dialog's type picker.
const FIELD_TYPE_HELP: Record<CustomFieldType, string> = {
  enum: "Text from a small set of options (up to 100) that can be filtered by picking. Examples: Member; Lapsed; Prospect.",
  enum_multi:
    "Similar to Category but a person can have multiple values, comma-separated. Examples: Housing; Housing, Transit.",
  number: "Continuous-valued numbers that can be filtered by range. Examples: 12; 83; 79.",
  date: "Dates in YYYY-MM-DD format that can be filtered by range. Examples: 2026-03-14; 2026-01-10.",
  text: "Free text that can be filtered by searching for any part of it. Examples: 'Prefers evening visits'; 'Needs recontact'.",
  text_multi:
    "Identifiers that can be filtered by matching to one or more typed values. Examples: 74-013; 12-016.",
};

// Types whose full option set lives on the registry row.
const isPickerType = (t: CustomFieldType) => t === "enum" || t === "enum_multi";

type DataSearch = {
  status: "current" | "archived" | "all";
};

const STATUS_OPTIONS = [
  { value: "archived", label: "Archived" },
  { value: "all", label: "All versions" },
];

export const Route = createFileRoute("/$orgSlug/data/$datasetId")({
  // SearchSchemaInput keeps ?status optional at link/redirect sites while the
  // validated shape stays required.
  validateSearch: (search: { status?: string } & SearchSchemaInput): DataSearch => ({
    status: search.status === "archived" || search.status === "all" ? search.status : "current",
  }),
  loader: async ({ context: { queryClient }, params: { orgSlug, datasetId }, preload }) => {
    const rows = await queryClient.fetchQuery(datasetsListQuery());
    const exists = rows.some((r) => r.datasetId === datasetId);
    if (!exists) {
      // Redirect only on real navigations — a redirect thrown during a
      // hover preload gets committed and auto-navigates. Loader at /data
      // picks the fallback.
      if (preload) return;
      throw redirect({ to: "/$orgSlug/data", params: { orgSlug } });
    }
    // Prefetch the fields queries so the cards render complete on first paint.
    const readyVersionId =
      rows.find((r) => r.datasetId === datasetId && r.status === "ready")?.versionId ?? null;
    await Promise.all([
      queryClient.fetchQuery(customFieldsQuery(datasetId)),
      queryClient.fetchQuery(baseFieldsQuery(readyVersionId)),
    ]);
  },
  component: DatasetPage,
});

type VersionRow = Awaited<ReturnType<typeof client.datasets.list>>[number];

function DatasetPage() {
  const { session } = Route.useRouteContext();
  const { orgSlug, datasetId } = Route.useParams();
  const timezone = session?.user?.displayTimezone ?? DEFAULT_DISPLAY_TIMEZONE;

  // The data index redirects back here next visit.
  useRememberSelection(orgSlug, "data", datasetId);

  // The layout's observer owns the importing poll; this one just reads.
  const { data: versionRows } = useSuspenseQuery(datasetsListQuery());
  const versions = versionRows.filter((r) => r.datasetId === datasetId);
  const first = versions[0];
  if (!first) return null;

  return (
    <DatasetEditor
      key={datasetId}
      dataset={{
        datasetId,
        name: first.name,
        importer: first.importer,
        importFilter: first.importFilter,
        versions,
      }}
      orgSlug={orgSlug}
      timezone={timezone}
    />
  );
}

function DatasetEditor({
  dataset,
  orgSlug,
  timezone,
}: {
  dataset: {
    datasetId: string;
    name: string;
    importer: string;
    importFilter: VersionRow["importFilter"];
    versions: VersionRow[];
  };
  orgSlug: string;
  timezone: string;
}) {
  const queryClient = useQueryClient();
  // Loader-prefetched; suspense keeps the card from painting incomplete.
  const { data: fields } = useSuspenseQuery(customFieldsQuery(dataset.datasetId));
  const { data: importers } = useSuspenseQuery(importersQuery());
  // Versions arrive newest-first, so this is the latest ready version. The
  // key flips when an import lands — keep the old list up while the new
  // version's fields load instead of suspending the whole route.
  const readyVersionId = dataset.versions.find((v) => v.status === "ready")?.versionId ?? null;
  const { data: baseFields = [] } = useQuery({
    ...baseFieldsQuery(readyVersionId),
    placeholderData: keepPreviousData,
  });

  const importing = dataset.versions.some((v) => v.status === "importing");

  const [updateOpen, setUpdateOpen] = useState(false);
  const [appendOpen, setAppendOpen] = useState(false);

  const goToIndex = () => navigate({ to: "/$orgSlug/data", params: { orgSlug } });

  // Bulk equivalent of archiving each version row. A fully-archived
  // dataset leaves the rail, so exit to the index like the editors do.
  const archiveAll = useMutation({
    mutationFn: () => client.datasets.archiveAll({ datasetId: dataset.datasetId }),
    // Patch and navigate in one synchronous block: the /data index
    // redirect reads the list cache (an unpatched list bounces straight
    // back here), and batching the patch with the exit into a single
    // render avoids a "Unarchive all" flash.
    onSuccess: async () => {
      await queryClient.cancelQueries({ queryKey: ["datasets"] });
      queryClient.setQueryData<VersionRow[]>(
        ["datasets"],
        (old) =>
          old?.map((r) => (r.datasetId === dataset.datasetId ? { ...r, isArchived: true } : r)) ??
          old,
      );
      await goToIndex();
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
    onError: (e) => notify.error(e.message),
  });

  const renameDataset = useDatasetRename();

  // Round-trip partner: revives the whole dataset. Stays put, like the
  // editors' unarchive.
  const unarchiveAll = useMutation({
    mutationFn: () => client.datasets.unarchiveAll({ datasetId: dataset.datasetId }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
    onError: (e) => notify.error(e.message),
  });

  // null in URL = "current" (the default). The Filter helper maps null →
  // its allLabel option; we translate between that and the search param.
  const { status } = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });
  // A fully-archived dataset has an empty "Current" view — open on
  // Archived (accurately labeled) instead of a blank table. An explicit
  // filter pick still writes the URL and wins.
  const allVersionsArchived = dataset.versions.every((v) => v.isArchived);
  const effectiveStatus = status === "current" && allVersionsArchived ? "archived" : status;
  const filterValue = effectiveStatus === "current" ? null : effectiveStatus;
  const onStatusChange = (next: string | null) =>
    void navigate({
      search: (prev) => ({ ...prev, status: (next ?? "current") as DataSearch["status"] }),
    });
  const statusLabel =
    filterValue === null
      ? "Current"
      : (STATUS_OPTIONS.find((o) => o.value === filterValue)?.label ?? "Current");

  const invalidateFields = () => {
    // Both keys: this dataset's list (the card) and the active-dataset list
    // (the segment editor's filter catalog).
    void queryClient.invalidateQueries({ queryKey: ["custom-fields"] });
  };

  // Which field the edit dialog targets — held separately from the open flag
  // so the dialog body doesn't flash a fallback during the close animation.
  const [fieldTarget, setFieldTarget] = useState<FieldRow | null>(null);
  const [fieldDialogOpen, setFieldDialogOpen] = useState(false);

  return (
    <EditorPage>
      <EditorHeader title={dataset.name} subtitle={importerLabel(importers, dataset.importer)}>
        {allVersionsArchived ? (
          <Button variant="outline" onClick={() => unarchiveAll.mutate()}>
            <Icon name="archive-restore" className="size-4" />
            Unarchive all
          </Button>
        ) : (
          <Button
            variant="outline"
            onClick={() => archiveAll.mutate()}
            disabled={importing || dataset.versions.some((v) => v.isActive)}
          >
            <Icon name="archive" className="size-4" />
            Archive all
          </Button>
        )}
        <Filter
          icon={<Icon name="activity" className="size-3.5" />}
          label={statusLabel}
          value={filterValue}
          options={STATUS_OPTIONS}
          allLabel="Current"
          onChange={onStatusChange}
        />
        <Button variant="outline" onClick={() => setAppendOpen(true)}>
          <Icon name="columns-2" className="size-4" />
          Append
        </Button>
        <Button variant="outline" onClick={renameDataset.open}>
          <Icon name="pencil" className="size-4" />
          Rename
        </Button>
        {/* Until an import has actually landed you're still importing, not
            updating — a failed or in-flight first attempt isn't a version. */}
        <Button onClick={() => setUpdateOpen(true)} disabled={importing}>
          <Icon name="upload" className="size-4" />
          {readyVersionId ? "Update" : "Import"}
        </Button>
      </EditorHeader>

      <RenameDatasetDialog
        open={renameDataset.isOpen}
        onOpenChange={renameDataset.onOpenChange}
        currentName={dataset.name}
        pending={renameDataset.isPending}
        error={renameDataset.error}
        onSubmit={(name) => {
          if (name === dataset.name) {
            renameDataset.close();
            return;
          }
          renameDataset.mutate({ datasetId: dataset.datasetId, name });
        }}
      />
      <UpdateDialog
        open={updateOpen}
        onOpenChange={setUpdateOpen}
        datasetId={dataset.datasetId}
        datasetName={dataset.name}
        importer={dataset.importer}
        importFilter={dataset.importFilter}
        versions={dataset.versions}
        hasReadyVersion={readyVersionId != null}
        onUpdated={() => void queryClient.invalidateQueries({ queryKey: ["datasets"] })}
      />
      <AppendDialog
        open={appendOpen}
        onOpenChange={setAppendOpen}
        orgSlug={orgSlug}
        datasetId={dataset.datasetId}
        fields={fields}
        onAppended={invalidateFields}
      />
      <FieldDialog
        open={fieldDialogOpen}
        onOpenChange={setFieldDialogOpen}
        field={fieldTarget}
        onDone={invalidateFields}
      />

      <div className="flex min-h-0 flex-1 gap-6">
        <VersionsCard
          versions={dataset.versions}
          orgSlug={orgSlug}
          timezone={timezone}
          status={effectiveStatus}
          onAllArchived={goToIndex}
        />
        <FieldsCard
          fields={fields}
          baseFields={baseFields}
          importer={dataset.importer}
          importFilter={dataset.importFilter}
          hasImport={readyVersionId != null}
          onSelect={(f) => {
            setFieldTarget(f);
            setFieldDialogOpen(true);
          }}
        />
      </div>
    </EditorPage>
  );
}

// ---------------------------------------------------------------------------
// Versions
// ---------------------------------------------------------------------------

const GEOCODE_REASON_LABELS: Record<string, string> = {
  unparseable_house: "unparseable house",
  wrong_zip: "wrong ZIP",
  no_match: "no match",
};

function geocodeReasonLabel(reason: string): string {
  return GEOCODE_REASON_LABELS[reason] ?? reason.replaceAll("_", " ");
}

function geocodeFailuresHref(orgSlug: string, versionId: string): string {
  return `/api/web/${orgSlug}/geocode-failures?versionId=${encodeURIComponent(versionId)}`;
}

function VersionsCard({
  versions,
  orgSlug,
  timezone,
  status,
  onAllArchived,
}: {
  versions: VersionRow[];
  orgSlug: string;
  timezone: string;
  status: DataSearch["status"];
  // Fired when archiving a row leaves no unarchived versions — the
  // dataset has left the rail, so the parent exits to the index.
  // Returns the navigation promise so the caller can leave-then-refresh.
  onAllArchived: () => void | Promise<void>;
}) {
  const queryClient = useQueryClient();

  const makeActive = useMutation({
    mutationFn: (versionId: string) => client.datasets.makeActive({ versionId }),
    // A new active version replaces the manifest that gates the editors, and the
    // election list the voting-history-detail filter picks from. Remove both (not
    // just invalidate) so those editors re-fetch clean — a hard-cached query
    // would otherwise render stale for a frame. Invalidate the rest — counts,
    // dataset-scoped lists — so they re-resolve on next read.
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: ["manifest"] });
      queryClient.removeQueries({ queryKey: ["elections"] });
      void queryClient.invalidateQueries();
    },
    onError: (e) => notify.error(e.message),
  });
  const archive = useMutation({
    mutationFn: (versionId: string) => client.datasets.archive({ versionId }),
    // Patch the row, then exit if it was the last unarchived version —
    // in the same synchronous block, so the /data index redirect sees
    // the patched list and the header swap never renders mid-exit.
    onSuccess: async (_data, versionId) => {
      await queryClient.cancelQueries({ queryKey: ["datasets"] });
      queryClient.setQueryData<VersionRow[]>(
        ["datasets"],
        (old) =>
          old?.map((r) => (r.versionId === versionId ? { ...r, isArchived: true } : r)) ?? old,
      );
      if (versions.every((v) => v.isArchived || v.versionId === versionId)) await onAllArchived();
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
    onError: (e) => notify.error(e.message),
  });
  const unarchive = useMutation({
    mutationFn: (versionId: string) => client.datasets.unarchive({ versionId }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["datasets"] }),
    onError: (e) => notify.error(e.message),
  });

  const visible = versions.filter((v) =>
    status === "all" ? true : status === "archived" ? v.isArchived : !v.isArchived,
  );

  // Newest ready version with unmatched people — surfaces a post-import
  // Callout so drops aren't only visible inside Details.
  const geocodeNotice = visible.find(
    (v) => v.status === "ready" && (v.geocoding?.unmatched ?? 0) > 0,
  );
  const [dismissedGeocodeVersionId, setDismissedGeocodeVersionId] = useState<string | null>(null);
  const showGeocodeNotice =
    geocodeNotice != null && geocodeNotice.versionId !== dismissedGeocodeVersionId;

  // Which version the details / failures dialogs show — held separately from
  // the open flag so the dialog body doesn't flash a fallback during the close
  // animation.
  const [detailsVersion, setDetailsVersion] = useState<VersionRow | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [failuresVersion, setFailuresVersion] = useState<VersionRow | null>(null);
  const [failuresOpen, setFailuresOpen] = useState(false);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <DetailsDialog
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        version={detailsVersion}
        timezone={timezone}
      />
      <FailuresDialog
        open={failuresOpen}
        onOpenChange={setFailuresOpen}
        version={failuresVersion}
        orgSlug={orgSlug}
      />
      {showGeocodeNotice && geocodeNotice.geocoding ? (
        <GeocodeCallout
          geocoding={geocodeNotice.geocoding}
          versionLabel={`v${geocodeNotice.versionNumber}`}
          onDismiss={() => setDismissedGeocodeVersionId(geocodeNotice.versionId)}
        />
      ) : null}
      <Table containerClassName="min-h-0 flex-1 overflow-y-auto" className="table-fixed">
        <TableHeader className="[&_th]:sticky [&_th]:top-0 [&_th]:z-10 [&_th]:bg-background">
          <TableRow>
            <TableHead className="w-15">Version</TableHead>
            <TableHead className="w-36">Status</TableHead>
            <TableHead>People</TableHead>
            <TableHead>Imported</TableHead>
            <TableHead className="w-15">Active</TableHead>
            <TableHead className="w-9" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {visible.length === 0 ? (
            <TableRow className="h-10">
              <TableCell colSpan={6}>
                <Pill>
                  <span>No results</span>
                </Pill>
              </TableCell>
            </TableRow>
          ) : null}
          {visible.map((v) => {
            const status = STATUS_META[v.status ?? ""] ?? {
              label: v.status ?? "—",
              color: GRAY,
            };
            // While importing, always show a percentage (0% before the job has
            // written any progress) so it never reads as a bare "Importing".
            const pct =
              v.status === "importing"
                ? v.importTotalSteps
                  ? Math.min(100, Math.round(((v.importStep ?? 0) / v.importTotalSteps) * 100))
                  : 0
                : null;
            const unmatched = v.geocoding?.unmatched ?? 0;
            return (
              <TableRow key={v.versionId} className={cn(v.isArchived && "text-muted-foreground")}>
                <TableCell>
                  {/* A number is what a successful import earns. In-flight and
                      failed attempts hold one internally (it names their
                      DuckLake schema) but never show it. */}
                  <Pill className="tabular-nums">
                    {v.status === "ready" ? `v${v.versionNumber}` : ""}
                  </Pill>
                </TableCell>
                <TableCell>
                  <Pill color={status.color} className="tabular-nums">
                    <span className="truncate">
                      {pct != null ? `Importing (${pct}%)` : status.label}
                    </span>
                  </Pill>
                </TableCell>
                <TableCell>
                  <Pill variant="number" className="min-w-0">
                    <span className="truncate">
                      {v.rowCount != null ? v.rowCount.toLocaleString() : ""}
                      {unmatched > 0 ? (
                        <span className="text-muted-foreground">
                          {" "}
                          · {unmatched.toLocaleString()} failures
                        </span>
                      ) : null}
                    </span>
                  </Pill>
                </TableCell>
                <TableCell>
                  <Pill variant="number" className="min-w-0">
                    <span className="truncate">{formatDateTime(v.importedAt, timezone)}</span>
                  </Pill>
                </TableCell>
                <TableCell>
                  <Pill className="justify-center">
                    {v.isActive ? <Icon name="check" className="size-4" /> : null}
                  </Pill>
                </TableCell>
                <TableCell>
                  <VersionRowMenu
                    canActivate={!v.isActive && v.status === "ready" && !v.isArchived}
                    isArchived={v.isArchived}
                    canArchive={
                      !v.isActive &&
                      !v.isArchived &&
                      (v.status === "ready" || v.status === "failed")
                    }
                    canViewFailures={unmatched > 0}
                    onMakeActive={() => makeActive.mutate(v.versionId)}
                    onArchive={() => archive.mutate(v.versionId)}
                    onUnarchive={() => unarchive.mutate(v.versionId)}
                    onDetails={() => {
                      setDetailsVersion(v);
                      setDetailsOpen(true);
                    }}
                    onFailures={() => {
                      setFailuresVersion(v);
                      setFailuresOpen(true);
                    }}
                  />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

function GeocodeCallout({
  geocoding,
  versionLabel,
  onDismiss,
}: {
  geocoding: NonNullable<VersionRow["geocoding"]>;
  versionLabel: string;
  onDismiss?: () => void;
}) {
  const reasonBits = geocoding.byReason
    .map((r) => `${r.count.toLocaleString()} ${geocodeReasonLabel(r.reason)}`)
    .join(", ");
  return (
    <div className="flex flex-col gap-2">
      <Callout tone="warning">
        Imported {geocoding.matched.toLocaleString()} of {geocoding.totalPersons.toLocaleString()}{" "}
        people in {versionLabel}. {geocoding.unmatched.toLocaleString()} could not be geocoded
        {reasonBits ? ` (${reasonBits})` : ""}.
      </Callout>
      {onDismiss ? (
        <div>
          <Button variant="ghost" size="sm" onClick={onDismiss}>
            Dismiss
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function VersionRowMenu({
  canActivate,
  isArchived,
  canArchive,
  canViewFailures,
  onMakeActive,
  onArchive,
  onUnarchive,
  onDetails,
  onFailures,
}: {
  canActivate: boolean;
  isArchived: boolean;
  canArchive: boolean;
  canViewFailures: boolean;
  onMakeActive: () => void;
  onArchive: () => void;
  onUnarchive: () => void;
  onDetails: () => void;
  onFailures: () => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="outline" size="icon" className="h-8 w-full" />}>
        <Icon name="more-horizontal" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-44">
        <DropdownMenuItem disabled={!canActivate} onClick={onMakeActive}>
          <Icon name="check" />
          Make active
        </DropdownMenuItem>
        <DropdownMenuItem onClick={onDetails}>
          <Icon name="file-text" />
          Details
        </DropdownMenuItem>
        <DropdownMenuItem disabled={!canViewFailures} onClick={onFailures}>
          <Icon name="triangle-alert" />
          Failures
        </DropdownMenuItem>
        {isArchived ? (
          <DropdownMenuItem onClick={onUnarchive}>
            <Icon name="archive-restore" />
            Unarchive
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem variant="destructive" disabled={!canArchive} onClick={onArchive}>
            <Icon name="archive" />
            Archive
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function FailuresDialog({
  open,
  onOpenChange,
  version,
  orgSlug,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  version: VersionRow | null;
  orgSlug: string;
}) {
  const geocoding = version?.geocoding;
  const reasonBits =
    geocoding?.byReason
      .map((r) => `${r.count.toLocaleString()} ${geocodeReasonLabel(r.reason)}`)
      .join(", ") ?? "";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>Failures</DialogTitle>
        <DialogCloseX />
        <DialogDescription>
          {geocoding && version
            ? `Imported ${geocoding.matched.toLocaleString()} of ${geocoding.totalPersons.toLocaleString()} people in v${version.versionNumber}. ${geocoding.unmatched.toLocaleString()} could not be geocoded${reasonBits ? ` (${reasonBits})` : ""}.`
            : null}
        </DialogDescription>
        <div className="flex justify-end gap-2">
          <DialogClose render={<Button variant="outline" type="button" />}>Close</DialogClose>
          <Button
            disabled={!version || !geocoding}
            onClick={() => {
              if (!version) return;
              window.location.href = geocodeFailuresHref(orgSlug, version.versionId);
            }}
          >
            <Icon name="download" className="size-4" />
            Download
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

// One version's import at a glance: what ran and how it ended. The error
// comes from `dataset_versions.error` (null unless the import failed).
function DetailsDialog({
  open,
  onOpenChange,
  version,
  timezone,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  version: VersionRow | null;
  timezone: string;
}) {
  const { data: importers } = useSuspenseQuery(importersQuery());
  const importer = version ? findImporter(importers, version.importer) : null;
  const sources = Object.entries(version?.sources ?? {});
  const builtOn = builtOnLabel(
    importer,
    version?.sources ?? {},
    version?.baseVersionNumber ?? null,
  );
  const started = formatDateTime(version?.importedAt, timezone);
  const elapsed =
    version?.finishedAt && version.importedAt
      ? formatDuration(
          new Date(version.finishedAt).getTime() - new Date(version.importedAt).getTime(),
        )
      : null;
  const geocoding = version?.status === "ready" ? version.geocoding : null;
  const hasUnmatched = (geocoding?.unmatched ?? 0) > 0;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* Capped to the window; a long error scrolls inside its own box. */}
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col">
        <DialogTitle>Details</DialogTitle>
        <DialogCloseX />
        <DialogDescription render={<div />} className="flex flex-col gap-2">
          <p>
            {version?.status === "ready" ? `Imported v${version.versionNumber} of ` : "Import of "}
            {version?.name} with type {importerLabel(importers, version?.importer ?? "")}.
          </p>
          <p>
            {version?.status === "importing"
              ? `Started ${started}, still running.`
              : version?.finishedAt
                ? `Started ${started} and ${version.status === "failed" ? "failed" : "finished"} ${formatDateTime(version.finishedAt, timezone)} (duration ${elapsed}).`
                : `Started ${started}.`}
          </p>
          {sources.length > 0 ? (
            <p className="wrap-anywhere">
              {sources.length === 1 ? "Source: " : "Sources: "}
              {sources.map(([key, value], i) => (
                <span key={key}>
                  {i === 0 ? null : i === sources.length - 1 ? " and " : ", "}
                  {displaySource(value)} (“
                  {importer?.sources.find((s) => s.key === key)?.label ?? key}”)
                </span>
              ))}
              .
            </p>
          ) : null}
          {builtOn ? <p>{builtOn}</p> : null}
        </DialogDescription>
        {version?.status === "failed" ? (
          <Callout tone="error" className="min-h-0 overflow-y-auto whitespace-pre-line">
            {version.error ?? "Failed, but no error message was recorded."}
          </Callout>
        ) : version?.status === "importing" ? (
          <Callout tone="pending">Import in progress with no errors so far.</Callout>
        ) : hasUnmatched && geocoding && version ? (
          <GeocodeCallout geocoding={geocoding} versionLabel={`v${version.versionNumber}`} />
        ) : (
          <Callout tone="success">Completed with no errors.</Callout>
        )}
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Custom fields
// ---------------------------------------------------------------------------

type FieldRow = {
  customFieldId: string;
  label: string;
  fieldType: CustomFieldType;
  values: string[] | null;
  personCount: number;
  isArchived: boolean;
  // Latest upload's counts — null for fields predating count tracking.
  rowCount: number | null;
  matchedCount: number | null;
};

// Every custom field with its coverage, bars scaled to the largest. Click a
// row to rename/archive/clear; archived fields hide behind the footer toggle.
function FieldsCard({
  fields,
  baseFields,
  importer,
  importFilter,
  hasImport,
  onSelect,
}: {
  fields: FieldRow[];
  baseFields: Array<{ label: string; kind: string }>;
  importer: string;
  importFilter: VersionRow["importFilter"];
  // False until a version finishes importing — fields don't exist yet.
  hasImport: boolean;
  onSelect: (f: FieldRow) => void;
}) {
  const queryClient = useQueryClient();
  const { data: importers } = useSuspenseQuery(importersQuery());
  const [showArchived, setShowArchived] = useState(false);
  const visible = fields.filter((f) => showArchived || !f.isArchived);
  const sorted = [...visible].sort(
    (a, b) =>
      Number(a.isArchived) - Number(b.isArchived) ||
      b.personCount - a.personCount ||
      a.label.localeCompare(b.label),
  );
  const max = visible.reduce((m, f) => Math.max(m, f.personCount), 0);
  const hasArchived = fields.some((f) => f.isArchived);

  return (
    // -mt aligns the "Custom fields" heading with the versions table's
    // header text (border + pt-3 lands 3px below the th's centered text).
    <div className="-mt-[3px] flex min-h-0 w-80 shrink-0 flex-col rounded-md border border-border bg-card">
      <div className="flex flex-1 flex-col overflow-y-auto">
        <div className="px-3.5 pt-3 pb-2 text-sm text-muted-foreground">Dataset info</div>
        <div className="flex flex-col gap-1 p-2 pt-1 pb-3">
          {[
            { label: "Type", value: importerLabel(importers, importer) },
            {
              label: "Filter",
              value: importFilterLabel(findImporter(importers, importer), importFilter),
            },
          ]
            .filter((r) => r.value)
            .map((r) => (
              <div
                key={r.label}
                className="flex items-center justify-between gap-2 rounded-md px-1.5"
              >
                <span className="shrink-0 text-sm">{r.label}</span>
                <span className="min-w-0 truncate text-sm text-muted-foreground">{r.value}</span>
              </div>
            ))}
        </div>
        {sorted.length > 0 ? (
          <div className="px-3.5 pt-3 pb-1 text-sm text-muted-foreground">Custom fields</div>
        ) : null}
        <div className={cn("flex flex-col gap-0 p-2 pt-1", sorted.length === 0 && "hidden")}>
          {sorted.map((f) => (
            <button
              type="button"
              key={f.customFieldId}
              onClick={() => onSelect(f)}
              // Warm the dialog's examples during hover→click latency so it
              // opens complete instead of popping the section in.
              onMouseEnter={() => {
                if (!isPickerType(f.fieldType))
                  void queryClient.prefetchQuery(customFieldExamplesQuery(f.customFieldId));
              }}
              onMouseDown={(e) => e.preventDefault()}
              className={cn(
                "outline-none focus-visible:focus-ring",
                // min-h keeps rows a consistent height whether or not the
                // coverage bar wraps below a long label.
                "flex min-h-10 flex-col justify-center gap-1 rounded-md px-1.5 py-1 text-left hover:bg-muted",
                f.isArchived && "text-muted-foreground",
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-sm">{f.label}</span>
                <span className="shrink-0 text-sm text-muted-foreground tabular-nums">
                  {FIELD_TYPE_META[f.fieldType]} ·{" "}
                  {f.isArchived
                    ? `${f.personCount.toLocaleString()} (Archived)`
                    : f.personCount.toLocaleString()}
                </span>
              </div>
              <div className="h-1.5 rounded-full bg-foreground/10">
                <div
                  className="h-full rounded-full bg-foreground/40"
                  // Zero coverage → truly empty track; the 2% floor only applies
                  // to nonzero counts so small fields stay visible.
                  style={{
                    width: `${
                      !f.isArchived && f.personCount > 0 && max > 0
                        ? Math.max(2, (f.personCount / max) * 100)
                        : 0
                    }%`,
                  }}
                />
              </div>
            </button>
          ))}
        </div>
        {hasImport ? (
          <>
            <div className="px-3.5 pt-3 pb-2 text-sm text-muted-foreground">Base fields</div>
            <div className="flex flex-col gap-1 p-2 pt-1 pb-3">
              {baseFields.map((f) => (
                <div
                  key={f.label}
                  className="flex items-center justify-between gap-2 rounded-md px-1.5"
                >
                  <span className="min-w-0 truncate text-sm">{f.label}</span>
                  <span className="shrink-0 text-sm text-muted-foreground">
                    {BASE_KIND_LABELS[f.kind] ?? ""}
                  </span>
                </div>
              ))}
            </div>
          </>
        ) : null}
      </div>
      {hasArchived ? (
        <div className="flex items-center justify-between border-t border-border px-3 py-2.5">
          <span className="text-sm text-muted-foreground">Show archived custom fields</span>
          <Switch checked={showArchived} onCheckedChange={setShowArchived} />
        </div>
      ) : null}
    </div>
  );
}

// Keep in sync with the sampling LIMIT in the data server's
// /custom-fields/examples, which caps the scalar-field sample.
const EXAMPLE_LIMIT = 10;

// Rename / archive / clear a custom field. Rename is
// safe by construction (criteria and lake values are id-keyed); archive is
// display-only and a merge or replace into it revives it; clear deletes values
// for everyone (the field stays, at zero coverage).
function FieldDialog({
  open,
  onOpenChange,
  field,
  onDone,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  field: FieldRow | null;
  onDone: () => void;
}) {
  const [label, setLabel] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setLabel(field?.label ?? "");
      setError(null);
    }
  }

  // Category fields carry their full option set on the registry row — no
  // fetch; scalar fields sample the lake. null = still loading (the section
  // shell reserves its space and the chips fade in).
  const isEnum = field != null && isPickerType(field.fieldType);
  const { data: sampled } = useQuery({
    ...customFieldExamplesQuery(field?.customFieldId ?? ""),
    enabled: open && field != null && !isEnum,
  });
  const examples = isEnum ? (field?.values ?? []).slice(0, EXAMPLE_LIMIT) : (sampled ?? null);
  const moreCount = isEnum ? Math.max(0, (field?.values?.length ?? 0) - EXAMPLE_LIMIT) : 0;

  const done = () => {
    onDone();
    onOpenChange(false);
  };
  const rename = useMutation({
    mutationFn: (next: string) =>
      client.customFields.rename({ customFieldId: field!.customFieldId, label: next }),
    onSuccess: done,
    onError: (e) => setError(e.message),
  });
  const setArchived = useMutation({
    mutationFn: (archived: boolean) =>
      archived
        ? client.customFields.archive({ customFieldId: field!.customFieldId })
        : client.customFields.unarchive({ customFieldId: field!.customFieldId }),
    onSuccess: done,
    onError: (e) => setError(e.message),
  });
  const clear = useMutation({
    mutationFn: () => client.customFields.clear({ customFieldId: field!.customFieldId }),
    onSuccess: done,
    onError: (e) => setError(e.message),
  });

  const pending = rename.isPending || setArchived.isPending || clear.isPending;
  const changed = field != null && label.trim() !== field.label;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>Edit field</DialogTitle>
        <DialogDescription>
          Rename the field, clear its values from everyone, or archive to hide it until you need it
          again.
        </DialogDescription>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!changed || pending || !label.trim()) return;
            rename.mutate(label.trim());
          }}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Name</label>
            <Input
              value={label}
              onChange={(e) => {
                setError(null);
                setLabel(e.target.value);
              }}
              disabled={pending}
            />
          </div>

          <div className="grid grid-cols-3 gap-4">
            <div className="flex flex-col gap-1.5">
              <label className="text-sm text-muted-foreground">Type</label>
              {/* Static — retyping a field would invalidate already-typed
                  values; a different type needs a new field. */}
              <span className="w-fit rounded-md bg-muted px-2.5 py-1 text-sm">
                {field ? FIELD_TYPE_META[field.fieldType] : ""}
              </span>
            </div>
            <div className="flex flex-col gap-1.5">
              <label className="text-sm text-muted-foreground">Total</label>
              <span className="w-fit rounded-md bg-muted px-2.5 py-1 text-sm tabular-nums">
                {field?.rowCount != null ? field.rowCount.toLocaleString() : "—"}
              </span>
            </div>
            <div className="flex flex-col gap-1.5">
              <label className="text-sm text-muted-foreground">Matched</label>
              <span className="w-fit rounded-md bg-muted px-2.5 py-1 text-sm tabular-nums">
                {field?.matchedCount != null ? field.matchedCount.toLocaleString() : "—"}
              </span>
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-sm text-muted-foreground">Examples</label>
            {/* min-h reserves one chip row so late-arriving samples fade in
                without shifting the layout below. */}
            <div className="flex min-h-7 flex-wrap items-center gap-1.5">
              {examples == null ? null : examples.length === 0 ? (
                <span className="text-sm text-muted-foreground italic">No values yet</span>
              ) : (
                <>
                  {examples.map((v) => (
                    <span
                      key={v}
                      className={cn(
                        "max-w-40 truncate rounded-md bg-muted px-2.5 py-1 text-sm",
                        "animate-in fade-in duration-200",
                      )}
                    >
                      {v}
                    </span>
                  ))}
                  {moreCount > 0 ? (
                    <span className="text-sm text-muted-foreground">+{moreCount} more</span>
                  ) : null}
                </>
              )}
            </div>
          </div>

          {error ? <DialogError error={error} /> : null}
          <div className="mt-2 flex items-center justify-between gap-2">
            <div className="flex gap-2">
              {field?.isArchived ? (
                <Button
                  type="button"
                  variant="outline"
                  className="disabled:opacity-100"
                  disabled={pending}
                  onClick={() => setArchived.mutate(false)}
                >
                  <Icon name="archive-restore" className="size-4" />
                  Unarchive
                </Button>
              ) : (
                <Button
                  type="button"
                  variant="destructive"
                  className="disabled:opacity-100"
                  disabled={pending}
                  onClick={() => setArchived.mutate(true)}
                >
                  <Icon name="archive" className="size-4" />
                  Archive
                </Button>
              )}
              <Button
                type="button"
                variant="destructive"
                className="disabled:opacity-100"
                disabled={pending || field == null || field.personCount === 0}
                onClick={() => clear.mutate()}
              >
                Clear
              </Button>
            </div>
            <div className="flex gap-2">
              <DialogClose render={<Button variant="outline" type="button" />}>Cancel</DialogClose>
              <Button type="submit" disabled={!changed || !label.trim()} loading={pending}>
                Save
              </Button>
            </div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Dialogs: update / append
// ---------------------------------------------------------------------------

function UpdateDialog({
  open,
  onOpenChange,
  datasetId,
  datasetName,
  importer,
  importFilter,
  versions,
  hasReadyVersion,
  onUpdated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  datasetId: string;
  datasetName: string;
  importer: string;
  importFilter: VersionRow["importFilter"];
  versions: ReadonlyArray<VersionRow>;
  hasReadyVersion: boolean;
  onUpdated: () => void;
}) {
  const { data: importers } = useSuspenseQuery(importersQuery());
  const spec = findImporter(importers, importer);
  const base = updateBase(spec, versions);
  const filterLabel = importFilterLabel(spec, importFilter);
  const { orgSlug } = Route.useParams();
  const [sources, setSources] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const uploads = useSourceUploads(orgSlug, (key, value) => {
    setError(null);
    setSources((all) => ({ ...all, [key]: value }));
  });

  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setSources({});
      setError(null);
    }
  }

  const update = useMutation({
    mutationFn: () => client.datasets.update({ datasetId, sources: cleanSources(sources) }),
    onSuccess: () => {
      uploads.release();
      onUpdated();
      onOpenChange(false);
    },
    onError: (e) => setError(e.message),
  });

  const pending = update.isPending;
  const valid = spec != null && sourcesComplete(spec, sources, base) && !uploads.busy;

  // Closing without importing (Cancel, Esc) drops the form's uploads.
  const handleOpenChange = (next: boolean) => {
    if (!next) uploads.discard();
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent>
        <DialogTitle>{hasReadyVersion ? "Update dataset" : "Import dataset"}</DialogTitle>
        <DialogDescription>
          {hasReadyVersion ? (
            <>
              Imports a new version of{" "}
              <span className="font-medium text-foreground">{datasetName}</span>. Segments and
              campaigns carry over; the new version stays inactive until you make it active.
            </>
          ) : (
            <>
              Imports <span className="font-medium text-foreground">{datasetName}</span>. It becomes
              available once the import finishes.
            </>
          )}{" "}
          Type: {spec?.label ?? importer}
          {filterLabel ? <>, filtered to {filterLabel}</> : null}.
        </DialogDescription>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid || pending) return;
            update.mutate();
          }}
          className="flex flex-col gap-4"
        >
          {spec ? (
            <SourceInputs
              importer={spec}
              sources={sources}
              onChange={(next) => {
                setError(null);
                setSources(next);
              }}
              uploads={uploads}
              disabled={pending}
              base={base}
            />
          ) : (
            <Callout tone="error">This dataset type is no longer available.</Callout>
          )}
          {error ? <DialogError error={error} /> : null}
          <div className="mt-2 flex justify-end gap-2">
            <DialogClose render={<Button variant="outline" type="button" />}>Cancel</DialogClose>
            <Button type="submit" disabled={!valid} loading={pending}>
              {hasReadyVersion ? "Import version" : "Import"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// Pick-time inspection reads only what it must: parquet schemas come from the
// file's footer, parsed client-side (exact — no sniffing); CSVs send a head
// slice to the server so DuckDB stays the one dialect sniffer and the form
// shape can never diverge from what append will see. The full file crosses
// the wire once, on append.
const CSV_INSPECT_BYTES = 64 * 1024;

async function inspectFile(orgSlug: string, file: File): Promise<string[]> {
  const magic = await file.slice(0, 4).arrayBuffer();
  if (new TextDecoder().decode(magic) === "PAR1") {
    const { parquetMetadataAsync, parquetSchema } = await import("hyparquet");
    const metadata = await parquetMetadataAsync({
      byteLength: file.size,
      slice: (start: number, end?: number) => file.slice(start, end).arrayBuffer(),
    });
    const columns = parquetSchema(metadata).children.map((c) => c.element.name);
    if (columns.length !== 2)
      throw new Error(
        `File has ${columns.length} column${columns.length === 1 ? "" : "s"}, must have two (IDs and values).`,
      );
    return columns;
  }
  let body: Blob = file;
  if (file.size > CSV_INSPECT_BYTES) {
    // Trim the slice to the last complete line so DuckDB never sees a
    // mid-row truncation.
    const head = await file.slice(0, CSV_INSPECT_BYTES).text();
    const cut = head.lastIndexOf("\n");
    body = new Blob([cut > 0 ? head.slice(0, cut) : head]);
  }
  const res = await fetch(`/api/web/${orgSlug}/custom-field-inspect`, { method: "POST", body });
  if (!res.ok) throw new Error(await res.text());
  const { columns } = (await res.json()) as { columns: string[] };
  return columns;
}

type AppendStats = {
  fields: string[];
  rowCount: number;
  skippedCount: number;
  matchedCount: number | null;
};

// Pill-button single choice, shared by the Append dialog's rows.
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
            "outline-none focus-visible:focus-ring",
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

const FIELD_TYPE_OPTIONS = (Object.keys(FIELD_TYPE_META) as CustomFieldType[]).map((t) => ({
  value: t,
  label: FIELD_TYPE_META[t],
}));

type AppendMode = "new" | "merge" | "replace";

const APPEND_MODE_OPTIONS = [
  { value: "new", label: "New" },
  { value: "merge", label: "Merge" },
  { value: "replace", label: "Replace" },
] as const;

const APPEND_MODE_ACTION: Record<AppendMode, string> = {
  new: "Append",
  merge: "Merge",
  replace: "Replace",
};

const APPEND_MODE_HELP: Record<Exclude<AppendMode, "new">, string> = {
  merge: "Updated values assigned for people in the uploaded file but existing values are kept.",
  replace: "All values set by the ones in the uploaded file and other existing values are removed.",
};

// Append a file of (id, value) rows as a custom field — a new one, or merged
// into / replacing an existing field's values. Ingest is synchronous —
// the submit request parses, writes, and returns match stats (or the parse
// error) directly; there is no job or polling.
function AppendDialog({
  open,
  onOpenChange,
  orgSlug,
  datasetId,
  fields,
  onAppended,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgSlug: string;
  datasetId: string;
  fields: FieldRow[];
  onAppended: () => void;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  // From pick-time inspection (parquet footer client-side, CSV head via the
  // server); the rest of the form renders once it lands.
  const [fileInfo, setFileInfo] = useState<{ valueHeader: string } | null>(null);
  // Gates submit while pick-time inspection is in flight; deliberately no
  // loading UI — inspection is near-instant (parquet footer / 64KB CSV
  // head), and every indicator tried here (label swap, button spinner)
  // read as flicker in the common fast case.
  const [inspecting, setInspecting] = useState(false);
  // Latest pick wins: a slower inspection of an earlier pick is dropped.
  const pickRef = useRef(0);
  const [mode, setMode] = useState<AppendMode>("new");
  const [targetId, setTargetId] = useState<string | null>(null);
  const [fieldType, setFieldType] = useState<CustomFieldType>("enum");
  const [label, setLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showDuplicate, setShowDuplicate] = useState(false);
  const [stats, setStats] = useState<AppendStats | null>(null);
  const targetDropdown = useDeferredRadioDropdown({ onCommit: (v) => setTargetId(v || null) });

  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      pickRef.current++;
      setFile(null);
      setFileInfo(null);
      setInspecting(false);
      setMode("new");
      setTargetId(null);
      setFieldType("enum");
      setLabel("");
      setError(null);
      setShowDuplicate(false);
      setStats(null);
    }
  }

  const resetFeedback = () => {
    setError(null);
    setShowDuplicate(false);
  };

  const target = mode === "new" ? undefined : fields.find((f) => f.customFieldId === targetId);
  // An existing field keeps its type; the picker only chooses for new fields.
  const effectiveType = mode === "new" ? fieldType : (target?.fieldType ?? null);
  const newName = label.trim() || (fileInfo?.valueHeader ?? "");
  // Mirrors the server's case-insensitive taken-name check, which stays
  // authoritative. Surfaced on submit, like the dataset import dialog.
  const duplicate =
    mode === "new" &&
    newName.length > 0 &&
    fields.some((f) => f.label.trim().toLowerCase() === newName.toLowerCase());

  const submit = useMutation({
    mutationFn: async () => {
      if (!file || !fileInfo || !effectiveType) return;
      const params = new URLSearchParams({
        datasetId,
        fieldType: effectiveType,
        filename: file.name,
      });
      if (target) {
        params.set("customFieldId", target.customFieldId);
        if (mode === "replace") params.set("replace", "true");
      } else if (label.trim()) params.set("label", label.trim());
      const res = await fetch(`/api/web/${orgSlug}/custom-field-append?${params.toString()}`, {
        method: "POST",
        body: file,
      });
      if (!res.ok) throw new Error(await res.text());
      return (await res.json()) as AppendStats;
    },
    onSuccess: (res) => {
      if (!res) return;
      setStats(res);
      onAppended();
    },
    onError: (e) => setError(e.message),
  });

  const pending = submit.isPending;
  const valid =
    !inspecting && file != null && fileInfo != null && (mode === "new" || target != null);

  return (
    <Dialog open={open} onOpenChange={(next) => (pending && !next ? null : onOpenChange(next))}>
      <DialogContent>
        <DialogTitle>Append</DialogTitle>
        {stats ? null : (
          <DialogDescription>
            Add a column to this dataset from a file. Format should be two columns (IDs and values)
            and a header is required. Appended columns will apply to all dataset versions with
            matching IDs.
          </DialogDescription>
        )}
        {stats ? (
          <div className="flex flex-col gap-4">
            <Callout tone="success">
              {mode === "merge" ? "Merged" : mode === "replace" ? "Replaced" : "Appended"} column "
              <span className="font-medium">{stats.fields.join(", ")}</span>" with{" "}
              <span className="font-medium">{stats.rowCount.toLocaleString()}</span> rows
              {stats.matchedCount != null ? (
                <>
                  {" "}
                  and <span className="font-medium">
                    {stats.matchedCount.toLocaleString()}
                  </span>{" "}
                  matched people
                </>
              ) : null}
              .
              {stats.skippedCount ? (
                <>
                  {" "}
                  <span className="font-medium">{stats.skippedCount.toLocaleString()}</span> rows
                  without values were ignored.
                </>
              ) : null}
            </Callout>
            <div className="flex justify-end">
              <Button type="button" onClick={() => onOpenChange(false)}>
                Done
              </Button>
            </div>
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!valid || pending) return;
              if (duplicate) {
                setShowDuplicate(true);
                return;
              }
              setError(null);
              submit.mutate();
            }}
            className="flex flex-col gap-4"
          >
            <div className="flex flex-col gap-1.5">
              <label className="text-sm text-muted-foreground">File</label>
              <input
                ref={fileRef}
                type="file"
                accept=".csv,.tsv,.txt,.parquet"
                className="hidden"
                onChange={(e) => {
                  resetFeedback();
                  const next = e.target.files?.[0] ?? null;
                  const pick = ++pickRef.current;
                  if (!next) {
                    setFile(null);
                    setFileInfo(null);
                    return;
                  }
                  // File and its inspection land in one render, so the name
                  // and the fields it drives appear together.
                  setInspecting(true);
                  inspectFile(orgSlug, next)
                    .then((columns) => {
                      if (pick !== pickRef.current) return;
                      setFile(next);
                      setFileInfo({ valueHeader: columns[1]!.trim() });
                    })
                    .catch((err: Error) => {
                      if (pick !== pickRef.current) return;
                      setError(err.message);
                      setFile(null);
                      setFileInfo(null);
                    })
                    .finally(() => {
                      if (pick === pickRef.current) setInspecting(false);
                    });
                }}
              />
              <Button
                type="button"
                variant="outline"
                className="justify-start disabled:opacity-100"
                disabled={pending}
                onClick={() => fileRef.current?.click()}
              >
                <span className="truncate">
                  {file ? file.name : "Choose a file (CSV or Parquet)..."}
                </span>
              </Button>
            </div>

            {fileInfo ? (
              <>
                <div className="flex flex-col gap-1.5">
                  <label className="text-sm text-muted-foreground">Source name</label>
                  <span className="w-fit max-w-full truncate rounded-md bg-muted px-2.5 py-1 text-sm">
                    {fileInfo.valueHeader}
                  </span>
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className="text-sm text-muted-foreground">Field name</label>
                  <ChoiceButtons
                    options={APPEND_MODE_OPTIONS}
                    value={mode}
                    onChange={(m) => {
                      resetFeedback();
                      setMode(m);
                    }}
                    disabled={pending}
                  />
                  {mode === "new" ? (
                    <Input
                      value={label}
                      onChange={(e) => {
                        resetFeedback();
                        setLabel(e.target.value);
                      }}
                      placeholder={fileInfo.valueHeader}
                      disabled={pending}
                    />
                  ) : (
                    <DropdownMenu {...targetDropdown.menu}>
                      <DropdownMenuTrigger
                        disabled={pending}
                        className={cn(
                          "flex w-full items-center justify-between gap-1 rounded-md border border-border bg-background px-2 py-1 text-sm",
                          "enabled:hover:bg-muted disabled:cursor-not-allowed",
                        )}
                      >
                        <span className="truncate">
                          {target
                            ? `${target.label}${target.isArchived ? " (Archived)" : ""}`
                            : "Choose a field..."}
                        </span>
                        <Icon name="chevron-down" className="size-3.5 shrink-0" />
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="start" className="min-w-[var(--anchor-width)]">
                        <DropdownMenuRadioGroup {...targetDropdown.radio} value={targetId ?? ""}>
                          {fields.map((f) => (
                            <DropdownMenuRadioItem key={f.customFieldId} value={f.customFieldId}>
                              {f.label}
                              {f.isArchived ? " (Archived)" : null}
                            </DropdownMenuRadioItem>
                          ))}
                        </DropdownMenuRadioGroup>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                  {mode !== "new" ? (
                    <span className="text-sm text-muted-foreground italic">
                      {target ? (
                        <>
                          Existing type is{" "}
                          <span className="font-bold">{FIELD_TYPE_META[target.fieldType]}</span>
                          .{" "}
                        </>
                      ) : null}
                      {APPEND_MODE_HELP[mode]}
                    </span>
                  ) : null}
                  {showDuplicate ? (
                    <Callout tone="pending">
                      You already have a field named “{newName}”. You can “Merge” or “Replace” to
                      update the existing field.
                    </Callout>
                  ) : null}
                </div>
              </>
            ) : null}

            {fileInfo && mode === "new" ? (
              <div className="flex flex-col gap-1.5">
                <label className="text-sm text-muted-foreground">Type</label>
                <ChoiceButtons
                  options={FIELD_TYPE_OPTIONS}
                  value={fieldType}
                  onChange={(t) => {
                    resetFeedback();
                    setFieldType(t);
                  }}
                  disabled={pending}
                />
                <span className="text-sm text-muted-foreground italic">
                  {FIELD_TYPE_HELP[fieldType]}
                </span>
              </div>
            ) : null}

            {error ? <DialogError error={error} /> : null}
            <div className="mt-2 flex justify-end gap-2">
              <DialogClose render={<Button variant="outline" type="button" disabled={pending} />}>
                Cancel
              </DialogClose>
              <Button type="submit" disabled={!valid} loading={pending}>
                {APPEND_MODE_ACTION[mode]}
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
