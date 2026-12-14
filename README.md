# fetchartist

A plugin that fetches artist covers from multiple sources including MusicBrainz-linked services (Bandcamp, Discogs) and Wikipedia. The plugin uses MusicBrainz API to find external service URLs for artists and then fetches high-quality cover images from those services.

> [!NOTE]
> This was shamelessly vibecoded using GitHub Copilot.

## Features

- **MusicBrainz Integration**: Uses MusicBrainz API to find artist profiles on external services
- **Multiple Sources**: Supports Bandcamp, Discogs, Wikipedia, and Last.fm
- **Priority-based Fetching**: Configurable source priority order
- **Fallback Support**: Falls back to Last.fm if MusicBrainz sources are unavailable
- **High-Quality Images**: Fetches the highest available image quality from each service

## Installation

The plugin requires `pylast`, `requests`, and `beautifulsoup4` which can be installed using `pip` on the host machine.

```sh
sudo pip install pylast requests beautifulsoup4
```

Afterwards, beets has to be configured to use the plugin.

```sh
pluginpath:
  ~/fetchartist

plugins: fetchartist
```

## Configuration

The configuration is located in the fetchartist section.

### Basic Configuration

```sh
fetchartist:
  filename: "poster"  # Filename for artist images (defaults to artist name)
  sources:            # Source priority order (first successful source is used)
    - bandcamp
    - discogs
    - wikipedia
    - lastfm
  discogs_token: ""    # Discogs personal access token (optional)
```

### Available Sources

- **bandcamp**: Fetches from Bandcamp artist pages
- **discogs**: Extracts images from Discogs artist pages
- **wikipedia**: Fetches artist photos from Wikipedia pages
- **lastfm**: Fallback to Last.fm HTML parsing

### Source Details

#### Bandcamp
- Extracts artist images from Bandcamp pages
- Looks for bio-pic images or header background images
- High-quality artist photos

#### Discogs
- Extracts images from Discogs artist pages
- Handles both direct images and background styles
- Attempts to retrieve larger versions of thumbnail images
- Uses MusicBrainz Discogs relationship URLs
- **Optional**: Configure personal access token to avoid 403 bot detection

**Discogs Token Setup** (optional but recommended):
1. Visit [Discogs Developer Settings](https://www.discogs.com/settings/developers)
2. Create a new personal access token
3. Add token to beets config:
   ```sh
   fetchartist:
     discogs_token: "your_discogs_token_here"
   ```

#### Wikipedia
- Fetches artist photos from Wikipedia using Wikidata entries linked from MusicBrainz
- Uses Wikidata API to get structured data about artists (P18: Image, P154: Logo)
- Downloads high-resolution images from Wikimedia Commons
- Much more reliable than name-based Wikipedia search
- No authentication required - completely free to use

#### Last.fm
- Legacy fallback method
- Parses HTML to extract artist images
- Enhanced image quality processing

## Usage

This plugin supports beets queries to filter which artists to process.

### Basic Usage

```sh
Usage: beet fetchartist [options] [QUERY]

Options:
-h, --help   show this help message and exit
-f, --force  force overwrite existing artist covers
-q, --query  show missing artist art only (no downloading)
-p, --pretend pretend mode: show what would be fetched without saving
```

### Query Examples

**Process all artists in library:**
```sh
beet fetchartist
```

**Process specific artist:**
```sh
beet fetchartist "Radiohead"
```

**Process multiple artists:**
```sh
beet fetchartist "Radiohead" "Pink Floyd"
```

**Use beets query syntax:**
```sh
beet fetchartist "artist:Beatles"
beet fetchartist "albumartist:Various Artists"
```

**Complex queries:**
```sh
beet fetchartist "genre:Rock artist:Queen"
beet fetchartist "year:2020..2023"
```

**Query missing artist art:**
```sh
beet fetchartist -q
beet fetchartist -q "Radiohead"
beet fetchartist -q "genre:Jazz"
```

**Pretend mode (dry run):**
```sh
beet fetchartist -p
beet fetchartist -p "Radiohead"
beet fetchartist -p "genre:Rock"
beet fetchartist -p -f "artist:Beatles"  # pretend with force
```

### Query Behavior

- **Simple queries** (like "Radiohead") automatically search both `artist` and `albumartist` fields
- **Field-specific queries** (like "artist:Beatles") are passed through as-is
- **No query** processes all items in the library
- Queries are converted to match only artist-related fields to ensure artist-only processing

## How It Works

1. **MusicBrainz Lookup**: Searches MusicBrainz for the artist by name
2. **URL Relationships**: Retrieves external service URLs from MusicBrainz relationships
3. **Priority Fetching**: Tries each configured source in priority order
4. **Image Extraction**: Downloads and validates cover images from successful sources
5. **Fallback**: Falls back to Last.fm if no MusicBrainz sources succeed

## MusicBrainz Integration

The plugin relies on MusicBrainz relationship types to find artist profiles on external services:

- **Bandcamp**: `c550166e-0548-4a18-b1d4-e2ae423a3e88`
- **Discogs**: `04a5b104-a4c2-4bac-99a1-7b837c37d9e4`
- **Wikidata**: `689870a4-a1e4-4912-b17f-7b2664215698` (used for Wikipedia images)

For best results, ensure artists in your library have proper MusicBrainz artist MBIDs and that their external service URLs are linked in MusicBrainz.
