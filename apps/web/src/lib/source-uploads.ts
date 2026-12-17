// Uploads for an import form's sources, one per source key, each starting as
// soon as its file is picked. A finished upload becomes the source's value
// (`upload:<id>/<filename>`); until then the row shows progress, a wait for the
// connection to return, or an error to retry. Uploads the form never submits are
// deleted when it's discarded.

import { useEffect, useRef, useState } from "react";
import { DetailedError, Upload } from "tus-js-client";
import { uploadSource } from "~/lib/importers";

export type SourceUpload = {
  file: File;
  sent: number;
  // The browser went offline; the upload picks up again once it's back.
  offline: boolean;
  error: string | null;
  // Whether trying again could work: not for a file over the limit or an
  // upload that's gone.
  canRetry: boolean;
};

// Each request carries this much of the file: small enough to stay under
// proxies' body limits, large enough that a big file isn't thousands of trips.
const CHUNK_BYTES = 16 * 1024 * 1024;

// The upload as a source, from its URL: the last segment is the stored key
// (`uploads/<org>/<id>/<filename>`), base64url-encoded. The filename comes from
// the key, as the server made it safe to store.
function sourceFromUrl(url: string): string {
  const encoded = url.split("/").pop()!;
  const bytes = Uint8Array.from(atob(encoded.replace(/-/g, "+").replace(/_/g, "/")), (c) =>
    c.charCodeAt(0),
  );
  const [, , uploadId, filename] = new TextDecoder().decode(bytes).split("/");
  return uploadSource(uploadId!, filename!);
}

function failure(error: Error): { error: string; canRetry: boolean } {
  const status = error instanceof DetailedError ? error.originalResponse?.getStatus() : undefined;
  if (status === 413)
    return { error: "Uploads are limited to 3GB, use a link instead.", canRetry: false };
  if (status === 404)
    return { error: "This upload expired. Choose the file again.", canRetry: false };
  if (status === 401)
    return { error: "You've been signed out. Sign in again, then retry.", canRetry: true };
  return { error: "The upload stopped. Check your connection, then retry.", canRetry: true };
}

export function useSourceUploads(
  orgSlug: string,
  onUploaded: (key: string, source: string) => void,
) {
  const [uploads, setUploads] = useState<Record<string, SourceUpload>>({});
  // Live tus uploads by source key, and the URLs of finished ones the form
  // hasn't submitted yet (so a discard can delete them).
  const live = useRef(new Map<string, Upload>());
  const finished = useRef(new Map<string, string>());
  const uploaded = useRef(onUploaded);
  uploaded.current = onUploaded;

  const patch = (key: string, next: Partial<SourceUpload>) =>
    setUploads((all) => (all[key] ? { ...all, [key]: { ...all[key], ...next } } : all));
  const drop = (key: string) =>
    setUploads((all) => {
      const { [key]: _, ...rest } = all;
      return rest;
    });

  const start = (key: string, file: File) => {
    void cancel(key);
    const upload = new Upload(file, {
      endpoint: `/api/web/${encodeURIComponent(orgSlug)}/uploads/`,
      chunkSize: CHUNK_BYTES,
      retryDelays: [0, 1000, 3000, 5000, 10000],
      metadata: { filename: file.name },
      removeFingerprintOnSuccess: true,
      onProgress: (sent) => patch(key, { sent }),
      onError: (error) => {
        // tus doesn't retry while the browser reports itself offline, so wait
        // for the connection instead of calling it a failure.
        if (!navigator.onLine) {
          patch(key, { offline: true });
          window.addEventListener("online", () => retry(key), { once: true });
          return;
        }
        patch(key, failure(error));
      },
      onSuccess: () => {
        live.current.delete(key);
        finished.current.set(key, upload.url!);
        drop(key);
        uploaded.current(key, sourceFromUrl(upload.url!));
      },
    });
    live.current.set(key, upload);
    setUploads((all) => ({
      ...all,
      [key]: { file, sent: 0, offline: false, error: null, canRetry: false },
    }));
    // Picking the same file again after a reload continues where it stopped.
    void upload.findPreviousUploads().then((previous) => {
      if (previous[0]) upload.resumeFromPreviousUpload(previous[0]);
      upload.start();
    });
  };

  const retry = (key: string) => {
    const upload = live.current.get(key);
    if (!upload) return;
    patch(key, { offline: false, error: null });
    upload.start();
  };

  // Stop and delete the source's upload, whether in flight or finished.
  async function cancel(key: string) {
    const upload = live.current.get(key);
    live.current.delete(key);
    drop(key);
    if (upload) await upload.abort(true).catch(() => {});
    const url = finished.current.get(key);
    finished.current.delete(key);
    if (url) await Upload.terminate(url).catch(() => {});
  }

  // The form closed without importing: delete everything it uploaded.
  const discard = () => {
    for (const key of [...live.current.keys(), ...finished.current.keys()]) void cancel(key);
  };

  // The form imported: its finished uploads now belong to the import job.
  const release = () => finished.current.clear();

  const busy = Object.keys(uploads).length > 0;

  // Closing the tab would abandon the uploads; let the browser ask first.
  useEffect(() => {
    if (!busy) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [busy]);

  return { uploads, busy, start, retry, cancel, discard, release };
}

export type SourceUploads = ReturnType<typeof useSourceUploads>;
