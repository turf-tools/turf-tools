import { createRouterClient } from "@orpc/server";
import { expect } from "vite-plus/test";
import { nativeRouter } from "../src/rpc";
import { rpcTest } from "./rpc.setup";

const TURF_ID = "11111111-1111-4111-8111-111111111111";

rpcTest("canvass.pull never returns canvasser attribution", async ({ rpc }) => {
  await rpc.db.execute(`CREATE SCHEMA app`);
  await rpc.db.execute(`
    CREATE TABLE app.canvass_events (
      sequence bigserial NOT NULL,
      client_event_id text,
      turf_id uuid NOT NULL,
      walk_id uuid,
      canvasser_id text,
      canvasser_name text,
      canvasser_phone text,
      person_id text,
      door_id text,
      building_id text,
      kind text NOT NULL,
      payload jsonb NOT NULL,
      input_type text,
      created_at timestamptz NOT NULL,
      received_at timestamptz DEFAULT now() NOT NULL
    )
  `);
  await rpc.db.execute(`
    INSERT INTO app.canvass_events
      (client_event_id, turf_id, canvasser_id, canvasser_name, canvasser_phone,
       person_id, kind, payload, created_at)
    VALUES
      ('evt-1', '${TURF_ID}', 'c-1', 'Pat Canvasser', '555-0100',
       'p-1', 'note', '{"kind":"note","text":"hi"}', now())
  `);

  const native = createRouterClient(nativeRouter, { context: { db: rpc.db } });
  const { events, cursor } = await native.canvass.pull({ turfId: TURF_ID });

  expect(events).toHaveLength(1);
  const event = events[0]!;
  expect(event).not.toHaveProperty("canvasserId");
  expect(event).not.toHaveProperty("canvasserName");
  expect(event).not.toHaveProperty("canvasserPhone");
  expect(event.clientEventId).toBe("evt-1");
  expect(event.personId).toBe("p-1");
  expect(event.payload).toEqual({ kind: "note", text: "hi" });
  expect(cursor).toBe(event.sequence);
});
