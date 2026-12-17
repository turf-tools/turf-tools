// File uploads over tus (resumable, in pieces): the browser sends each file
// through this server to the deployment's bucket, or to a local directory where
// no bucket is configured (dev). Each upload is stored as
// `uploads/<organizationId>/<uploadId>/<filename>`, so an org can only ever reach
// its own uploads, and the key ends in the file's own name for importers to read
// its format from. The import job refers to one as an `upload:` source and reads
// it from the same place (`apps/data/src/uploads.py`), which also sweeps away
// uploads nobody imported.

import { tmpdir } from "node:os";
import { join } from "node:path";
import { FileStore } from "@tus/file-store";
import { S3Store } from "@tus/s3-store";
import { type DataStore, Server } from "@tus/server";

// Room for a statewide file (New York's is ~1.7GB zipped) with headroom.
const MAX_UPLOAD_BYTES = 3 * 1024 * 1024 * 1024;

// How long an unfinished upload can still be resumed.
const EXPIRATION_MS = 24 * 60 * 60 * 1000;

// Where dev keeps uploads, with no bucket. The data server reads the same path.
const LOCAL_UPLOADS_DIR = join(tmpdir(), "turf-tools-uploads");

function uploadKey(organizationId: string, uploadId: string, filename: string): string {
  return `uploads/${organizationId}/${uploadId}/${filename}`;
}

// The file's name, made safe as the last part of a storage key: no folders, and
// only letters, digits, spaces, dots, dashes, and underscores.
function storedFilename(name: string | null | undefined): string {
  const base = (name ?? "").split(/[/\\]/).pop() ?? "";
  const safe = base
    .replace(/[^\w. -]+/g, "_")
    .slice(-200)
    .trim();
  return safe && safe !== "." && safe !== ".." ? safe : "file";
}

// tus's S3 store can't remove a finished upload: it first aborts the upload's
// multipart session, which finishing already closed, and the bucket's "no such
// upload" stops it before anything is deleted. So when that's the reason, delete
// the file and tus's record of it here.
class BucketStore extends S3Store {
  override async remove(id: string): Promise<void> {
    try {
      await super.remove(id);
    } catch (error) {
      if ((error as { status_code?: number }).status_code !== 404) throw error;
      for (const Key of [id, `${id}.info`]) {
        await this.client.deleteObject({ Bucket: this.bucket, Key });
      }
      await this.clearCache(id);
    }
  }
}

// The bucket the data server uses (`StorageConfig` in apps/data/src/settings.py),
// configured the same way: an explicit endpoint with a static key pair, or AWS's
// own credential chain when there's no endpoint.
function storageStore(): DataStore | null {
  const bucket = process.env.STORAGE_BUCKET;
  if (!bucket) return null;
  const endpoint = process.env.STORAGE_ENDPOINT_URL;
  const accessKeyId = process.env.STORAGE_ACCESS_KEY_ID;
  const secretAccessKey = process.env.STORAGE_SECRET_ACCESS_KEY;
  return new BucketStore({
    s3ClientConfig: endpoint
      ? {
          bucket,
          endpoint: endpoint.includes("//") ? endpoint : `https://${endpoint}`,
          region: process.env.STORAGE_REGION || "auto",
          forcePathStyle: process.env.STORAGE_URL_STYLE !== "vhost",
          credentials:
            accessKeyId && secretAccessKey ? { accessKeyId, secretAccessKey } : undefined,
        }
      : { bucket, region: process.env.AWS_REGION || "us-east-1" },
    // Object tagging isn't supported by every S3-compatible provider, and
    // nothing here needs it.
    useTags: false,
    expirationPeriodInMilliseconds: EXPIRATION_MS,
  });
}

let store: DataStore | null = null;
let server: Server | null = null;

function datastore(): DataStore {
  store ??=
    storageStore() ??
    new FileStore({ directory: LOCAL_UPLOADS_DIR, expirationPeriodInMilliseconds: EXPIRATION_MS });
  return store;
}

// The org each in-flight request acts for, set by the route after its
// permission check and read by tus's hooks, which see only the request.
const requestOrg = new WeakMap<Request, string>();

function orgOf(req: Request): string {
  const organizationId = requestOrg.get(req);
  if (!organizationId) throw { status_code: 401, body: "Unauthorized\n" };
  return organizationId;
}

function tusServer(): Server {
  server ??= new Server({
    // Unused: `generateUrl` builds each upload's URL under its org's route.
    path: "/api/web/uploads",
    datastore: datastore(),
    maxSize: MAX_UPLOAD_BYTES,
    // Same-origin only; no other site may call this.
    allowedOrigins: () => false,
    namingFunction: (req, metadata) =>
      uploadKey(orgOf(req), crypto.randomUUID(), storedFilename(metadata?.filename)),
    // The id holds slashes, so it travels base64url-encoded in the URL.
    generateUrl: (req, { id }) => {
      const orgSlug = new URL(req.url).pathname.split("/")[3];
      return `/api/web/${orgSlug}/uploads/${Buffer.from(id).toString("base64url")}`;
    },
    getFileIdFromRequest: (_req, lastPath) =>
      lastPath ? Buffer.from(lastPath, "base64url").toString() : undefined,
    onIncomingRequest: async (req, id) => {
      if (!id.startsWith(`uploads/${orgOf(req)}/`)) {
        throw { status_code: 404, body: "Upload not found\n" };
      }
    },
  });
  return server;
}

// Serve one tus request for an org whose permission the caller has checked.
export async function handleUpload(request: Request, organizationId: string): Promise<Response> {
  requestOrg.set(request, organizationId);
  return tusServer().handleWeb(request);
}

// Whether the org's upload exists and has received every byte.
export async function isUploadComplete(organizationId: string, uploadId: string, filename: string) {
  try {
    const upload = await datastore().getUpload(uploadKey(organizationId, uploadId, filename));
    return upload.size != null && upload.offset === upload.size;
  } catch {
    return false;
  }
}
