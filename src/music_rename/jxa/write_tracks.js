// Applies field changes read from a JSON file (argv[0]).
// Each change: {pid, field: "artist"|"albumArtist"|"name"|"album", old, new}.
// A change is written only if the current value still equals `old` (optimistic lock).
ObjC.import("Foundation");

function readFile(path) {
  const s = $.NSString.stringWithContentsOfFileEncodingError(path, $.NSUTF8StringEncoding, null);
  if (s.isNil()) {
    throw new Error("CANNOT_READ_INPUT");
  }
  return s.js;
}

const FIELDS = new Set(["artist", "albumArtist", "name", "album"]);

function run(argv) {
  const music = Application("Music");
  if (!music.running()) {
    throw new Error("MUSIC_NOT_RUNNING");
  }
  const changes = JSON.parse(readFile(argv[0]));
  const tracks = music.libraryPlaylists[0].tracks;
  const ids = tracks.persistentID();
  const index = {};
  for (let i = 0; i < ids.length; i++) {
    index[ids[i]] = i;
  }
  const results = [];
  for (const c of changes) {
    try {
      const i = index[c.pid];
      if (i === undefined) {
        results.push({ status: "error", message: "track not found" });
        continue;
      }
      const t = tracks[i];
      if (t.persistentID() !== c.pid) {
        results.push({ status: "error", message: "library changed during write" });
        continue;
      }
      if (!FIELDS.has(c.field)) {
        results.push({ status: "error", message: "unknown field " + c.field });
        continue;
      }
      const current = t[c.field]();
      if (current !== c.old) {
        results.push({ status: "conflict", message: "current value: " + current });
        continue;
      }
      t[c.field] = c.new;
      results.push({ status: "done", message: "" });
    } catch (e) {
      results.push({ status: "error", message: String(e) });
    }
  }
  return JSON.stringify(results);
}
