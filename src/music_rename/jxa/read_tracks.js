// Reads basic properties of every library track in bulk and prints them as JSON.
function run(argv) {
  const music = Application("Music");
  if (!music.running()) {
    throw new Error("MUSIC_NOT_RUNNING");
  }
  const tracks = music.libraryPlaylists[0].tracks;
  return JSON.stringify({
    persistentID: tracks.persistentID(),
    name: tracks.name(),
    album: tracks.album(),
    artist: tracks.artist(),
    albumArtist: tracks.albumArtist(),
    genre: tracks.genre(),
  });
}
