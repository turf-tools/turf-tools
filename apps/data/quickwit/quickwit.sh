#!/bin/sh
# Installed in front of the Quickwit binary in the data image, so the searcher
# and import-time `local-ingest` both pass through it. A deployment's storage
# endpoint may be a bare hostname, but Quickwit only takes a URL.
case "${QW_S3_ENDPOINT-}" in
  "") unset QW_S3_ENDPOINT ;;
  *://*) ;;
  *) export QW_S3_ENDPOINT="https://${QW_S3_ENDPOINT}" ;;
esac
exec /usr/local/libexec/quickwit "$@"
