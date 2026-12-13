const test = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

require("../js/history.js");

const ROOT = path.join(__dirname, "..");
const history = global.NB_HISTORY;

function readJson(rel) {
  return JSON.parse(fs.readFileSync(path.join(ROOT, rel), "utf8"));
}

const index = readJson("data/history/index.json");
const snaps = index.map(function (name) {
  return readJson(path.join("data/history", name));
});
const slots = readJson("data/province_slots.json");
const seasons = readJson("data/building_seasons.json");

function cycleTurn(cycle) {
  let found = 0;
  snaps.forEach(function (snap, index) {
    if (Number(snap.cycle) === cycle) found = index;
  });
  return found;
}

function ownerHash(owners) {
  const blob = Object.keys(owners)
    .map(Number)
    .sort(function (a, b) {
      return a - b;
    })
    .map(function (pid) {
      return pid + ":" + owners[pid];
    })
    .join("\n");
  return crypto.createHash("sha256").update(blob).digest("hex").slice(0, 16);
}

const END_HASH = {
  0: "27b9734cb9af0c3e",
  1: "70f55d8f8356b3c3",
  2: "ba23477c682c226a",
  3: "7d08f25634c930dc",
  4: "d5930ef7833c6cc6",
  5: "89256e0827127643",
  6: "2921ac9b24d50c81",
  7: "2921ac9b24d50c81",
};

test("folding a turn twice reuses that turn's computed view", function () {
  const winter = history.fold(snaps, 4, 3592);
  assert.equal(history.fold(snaps, 4, 3592), winter);
  assert.equal(winter.label, "Cycle 1, Winter");
  const spring = history.fold(snaps, 5, 3592);
  assert.notEqual(spring, winter);
  assert.equal(spring.label, "Cycle 2, Spring");
  assert.equal(history.fold(snaps, 4, 3592), winter);
  const otherWest = history.fold(snaps, 4, 100);
  assert.notEqual(otherWest, winter);
  assert.equal(history.fold(snaps, 4, 3592).label, "Cycle 1, Winter");
});

test("the slider has one start step and four seasons in every later cycle", function () {
  assert.equal(snaps.length, 29);
  assert.equal(snaps[0].label, "Start (Cycle 0)");
  assert.equal(snaps[snaps.length - 1].label, "Cycle 7, Winter");
  for (let cycle = 1; cycle <= 7; cycle += 1) {
    ["Spring", "Summer", "Autumn", "Winter"].forEach(function (season, offset) {
      const snap = snaps[1 + (cycle - 1) * 4 + offset];
      assert.equal(snap.cycle, cycle);
      assert.equal(snap.season, season);
      assert.equal(snap.label, "Cycle " + cycle + ", " + season);
    });
  }
});

test("each cycle still ends on the same owners as the old cycle snapshot", function () {
  for (let cycle = 0; cycle <= 7; cycle += 1) {
    const view = history.fold(snaps, cycleTurn(cycle), 3592);
    assert.equal(view.cycle, cycle);
    assert.equal(ownerHash(view.owners), END_HASH[cycle], "cycle " + cycle);
    if (cycle === 0) assert.equal(view.season, null);
    else assert.equal(view.season, "Winter");
  }
});

test("cycle 1 conquests land in winter, and cycle 6 splits spring from winter", function () {
  const spring = history.fold(snaps, cycleTurn(1) - 3, 3592);
  const winter = history.fold(snaps, cycleTurn(1), 3592);
  assert.equal(spring.label, "Cycle 1, Spring");
  assert.equal(spring.owners[2200], 276);
  assert.equal(winter.owners[2200], 21);
  const cycle6spring = snaps[cycleTurn(6) - 3];
  const cycle6winter = snaps[cycleTurn(6)];
  assert.equal(cycle6spring.transfers.length, 15);
  assert.equal(cycle6winter.transfers.length, 13);
  const early = history.fold(snaps, cycleTurn(6) - 3, 3592);
  cycle6spring.transfers.forEach(function (row) {
    assert.equal(early.owners[row.province], row.owner);
  });
  cycle6winter.transfers.forEach(function (row) {
    assert.notEqual(early.owners[row.province], row.owner);
  });
});

test("published building counts start at 212 and reach 1536 by cycle 7 winter", function () {
  const finalRank = history.rankOf(7, "Winter");
  const startRank = history.rankOf(0, null);
  const byProvince = new Map();
  let total = 0;
  let atStart = 0;
  let atEnd = 0;
  seasons.rows.forEach(function (row) {
    total += row.count;
    const key = row.province + "\0" + row.type;
    byProvince.set(key, (byProvince.get(key) || 0) + row.count);
    const rowRank = history.rankOf(row.cycle, row.season);
    if (rowRank <= startRank) atStart += row.count;
    if (rowRank <= finalRank) atEnd += row.count;
  });
  assert.equal(total, 1536);
  assert.equal(atEnd, 1536);
  assert.equal(atStart, 212);
  assert.ok(atStart < atEnd);
  let slotsTotal = 0;
  Object.keys(slots.provinces).forEach(function (pid) {
    const counts = {};
    (slots.provinces[pid].built || []).forEach(function (type) {
      counts[type] = (counts[type] || 0) + 1;
      slotsTotal += 1;
    });
    Object.keys(counts).forEach(function (type) {
      assert.equal(byProvince.get(pid + "\0" + type) || 0, counts[type], pid + " " + type);
    });
  });
  assert.equal(slotsTotal, 1536);
});
