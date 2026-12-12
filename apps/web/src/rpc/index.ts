import { z } from "zod";
import { memberPub, nativePub } from "./context";
import * as checkoutBoard from "./checkout/board";
import * as campaigns from "./web/campaigns";
import * as datasets from "./web/datasets";
import * as importers from "./web/importers";
import * as persons from "./web/persons";
import * as scripts from "./web/scripts";
import * as segments from "./web/segments";
import * as questions from "./web/questions";
import * as customFields from "./web/custom-fields";
import * as turfDrafts from "./web/turf-drafts";
import * as webTurfs from "./web/turfs";
import * as webUsers from "./web/users";
import * as webWalks from "./web/walks";
import * as progress from "./web/progress";
import * as reports from "./web/reports";
import * as results from "./web/results";
import * as zoneGroups from "./web/zone-groups";
import * as zones from "./web/zones";
import * as canvass from "./native/canvass";
import * as nativeWalks from "./native/walks";
import * as nativeScripts from "./native/scripts";
import * as nativeTurfs from "./native/turfs";

export const webRouter = {
  healthcheck: memberPub.input(z.object({}).optional()).handler(async ({ context }) => {
    await context.db.execute("SELECT 1 as ok");
    return { status: "ok", db: "connected" };
  }),
  campaigns: {
    list: campaigns.list,
    getById: campaigns.getById,
    create: campaigns.create,
    rename: campaigns.rename,
    setSelfCheckout: campaigns.setSelfCheckout,
    update: campaigns.update,
    clone: campaigns.clone,
    archive: campaigns.archive,
    unarchive: campaigns.unarchive,
    removeCheck: campaigns.removeCheck,
    remove: campaigns.remove,
  },
  datasets: {
    list: datasets.list,
    create: datasets.create,
    rename: datasets.rename,
    update: datasets.update,
    makeActive: datasets.makeActive,
    archive: datasets.archive,
    unarchive: datasets.unarchive,
    archiveAll: datasets.archiveAll,
    unarchiveAll: datasets.unarchiveAll,
    manifest: datasets.manifest,
    baseFields: datasets.baseFields,
    elections: datasets.elections,
  },
  importers: {
    list: importers.list,
  },
  segments: {
    list: segments.list,
    getById: segments.getById,
    create: segments.create,
    rename: segments.rename,
    clone: segments.clone,
    archive: segments.archive,
    unarchive: segments.unarchive,
    removeCheck: segments.removeCheck,
    remove: segments.remove,
    countCampaigns: segments.countCampaigns,
    updateCriteria: segments.updateCriteria,
    count: segments.count,
    countCascade: segments.countCascade,
    sample: segments.sample,
    countByKey: segments.countByKey,
    perimeters: segments.perimeters,
    listBuildings: segments.listBuildings,
  },
  persons: {
    search: persons.search,
    detail: persons.detail,
  },
  zoneGroups: {
    list: zoneGroups.list,
    getById: zoneGroups.getById,
    create: zoneGroups.create,
    createWithDefaultZone: zoneGroups.createWithDefaultZone,
    rename: zoneGroups.rename,
    clone: zoneGroups.clone,
    archive: zoneGroups.archive,
    unarchive: zoneGroups.unarchive,
    removeCheck: zoneGroups.removeCheck,
    remove: zoneGroups.remove,
    countCampaigns: zoneGroups.countCampaigns,
  },
  zones: {
    list: zones.list,
    getById: zones.getById,
    updateKeys: zones.updateKeys,
    rename: zones.rename,
    create: zones.create,
    remove: zones.remove,
    removeAllInGroup: zones.removeAllInGroup,
    reorder: zones.reorder,
  },
  turfs: {
    listForOrg: webTurfs.listForOrg,
    countForOrg: webTurfs.countForOrg,
    turfMapData: webTurfs.turfMapData,
    zoneMapData: webTurfs.zoneMapData,
    statsForCampaign: webTurfs.statsForCampaign,
    publishImpact: webTurfs.publishImpact,
    publish: webTurfs.publish,
  },
  walks: {
    listForOrg: webWalks.listForOrg,
    archive: webWalks.archive,
  },
  progress: {
    forOrg: progress.forOrg,
    byZone: progress.byZone,
    targets: progress.targets,
  },
  reports: {
    rows: reports.rows,
  },
  results: {
    aggregate: results.aggregate,
    eventsVersion: results.eventsVersion,
    perimeters: results.perimeters,
  },
  turfDrafts: {
    list: turfDrafts.list,
    replaceAll: turfDrafts.replaceAll,
    clearForCampaign: turfDrafts.clearForCampaign,
    autocut: turfDrafts.autocut,
    autocutStatus: turfDrafts.autocutStatus,
  },
  scripts: {
    list: scripts.list,
    getById: scripts.getById,
    create: scripts.create,
    rename: scripts.rename,
    clone: scripts.clone,
    archive: scripts.archive,
    unarchive: scripts.unarchive,
    removeCheck: scripts.removeCheck,
    remove: scripts.remove,
    countCampaigns: scripts.countCampaigns,
    lock: scripts.lock,
    unlock: scripts.unlock,
    addStep: scripts.addStep,
    removeStep: scripts.removeStep,
    reorderSteps: scripts.reorderSteps,
    updateTextStep: scripts.updateTextStep,
    setStepCondition: scripts.setStepCondition,
  },
  questions: {
    list: questions.list,
    listWithOptions: questions.listWithOptions,
    getById: questions.getById,
    liveUsage: questions.liveUsage,
    create: questions.create,
    clone: questions.clone,
    rename: questions.rename,
    updateText: questions.updateText,
    archive: questions.archive,
    unarchive: questions.unarchive,
    addResponseOption: questions.addResponseOption,
    removeResponseOption: questions.removeResponseOption,
    reorderResponseOptions: questions.reorderResponseOptions,
    updateResponseOptionText: questions.updateResponseOptionText,
  },
  customFields: {
    list: customFields.list,
    rename: customFields.rename,
    archive: customFields.archive,
    unarchive: customFields.unarchive,
    clear: customFields.clear,
    examples: customFields.examples,
  },
  users: {
    list: webUsers.list,
    invite: webUsers.invite,
    updateRole: webUsers.updateRole,
    archive: webUsers.archive,
    unarchive: webUsers.unarchive,
    resendInvite: webUsers.resendInvite,
    updateOwnName: webUsers.updateOwnName,
    updateOwnDisplayTimezone: webUsers.updateOwnDisplayTimezone,
  },
};

export const nativeRouter = {
  healthcheck: nativePub.input(z.object({}).optional()).handler(async ({ context }) => {
    await context.db.execute("SELECT 1 as ok");
    return { status: "ok", db: "connected" };
  }),
  turfs: {
    getById: nativeTurfs.getById,
    getByCode: nativeTurfs.getByCode,
    getData: nativeTurfs.getData,
  },
  scripts: {
    get: nativeScripts.get,
  },
  canvass: {
    appendResult: canvass.appendResult,
    appendNote: canvass.appendNote,
    pull: canvass.pull,
  },
  walks: {
    open: nativeWalks.open,
    close: nativeWalks.close,
  },
};

export const checkoutRouter = {
  meta: checkoutBoard.meta,
  listTurfs: checkoutBoard.listTurfs,
  listWalks: checkoutBoard.listWalks,
  progress: checkoutBoard.progress,
  turfMapData: checkoutBoard.turfMapData,
  zoneMapData: checkoutBoard.zoneMapData,
};

export type WebRouter = typeof webRouter;
export type NativeRouter = typeof nativeRouter;
export type CheckoutRouter = typeof checkoutRouter;
