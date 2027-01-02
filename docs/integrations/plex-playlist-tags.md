# Plex playlist preview

The Plex page's **Import** tab can show which songs in your Plex audio playlists
are already in your Floppy music. It only reads: no tag, track or play is
created, and nothing is written to Plex. Adding tags from playlists is not built.

1. Connect Plex and refresh your libraries.
2. Under **Tag from Plex playlists**, choose a server and load its playlists.
3. Tick playlists and preview the matches.

## How a song is matched

Only your own music is searched. The first rule that finds something wins.

1. MusicBrainz ID, when Plex sends one.
2. Plex's own ID, only when the title agrees too. These IDs are per server.
3. Title and artist, ignoring case and extra spaces. The track's artist is tried
   before the album's. "Various Artists" matches only on the same album.

The same song on two albums matches both. If one title and artist are clearly
different recordings, the album title decides, and otherwise the song is listed
as unclear. A song you have never played is listed as not in your music.

A preview covers up to 25 playlists and 5,000 songs.
