"""
Fetchartist plugin for beets.
"""
import os
import re
import json
import pylast
import requests

from bs4 import BeautifulSoup

from beets import config
from beets import plugins
from beets import ui
from beets import util as beetsutil

from beetsplug import util

CONTENT_TYPES = ["image/png", "image/jpeg"]
FILE_TYPES = ['png', 'jpg']

CONTENT_TYPE_TO_EXTENSION_MAP = {
    "image/png": "png",
    "image/jpeg": "jpg"
}

COVER_NAME_KEY = "filename"

# MusicBrainz relationship type UUIDs for external services
RELATIONSHIP_TYPES = {
    'bandcamp': 'c550166e-0548-4a18-b1d4-e2ae423a3e88',
    'discogs': '04a5b104-a4c2-4bac-99a1-7b837c37d9e4',  # Discogs relationship
    'wikidata': '689870a4-a1e4-4912-b17f-7b2664215698'  # Wikidata relationship
}

class MusicBrainzClient(object):
    """
    Client for interacting with MusicBrainz API to get artist external IDs.
    """
    BASE_URL = "https://musicbrainz.org/ws/2"
    
    def __init__(self, log):
        self.log = log
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'beets-fetchartist/1.0 (https://github.com/beetbox/beets)'
        })
    
    def search_artist(self, artist_name):
        """Search for an artist by name and return the MBID."""
        try:
            response = self.session.get(
                f"{self.BASE_URL}/artist/",
                params={
                    'query': f'artist:"{artist_name}"',
                    'limit': 1,
                    'fmt': 'json'
                }
            )
            response.raise_for_status()
            data = response.json()
            
            if data.get('artists'):
                return data['artists'][0]['id']
            return None
        except Exception as e:
            self.log.debug(u"MusicBrainz search failed: {}", str(e))
            return None
    
    def get_artist_urls(self, artist_mbid):
        """Get external URLs for an artist using their MBID."""
        try:
            response = self.session.get(
                f"{self.BASE_URL}/artist/{artist_mbid}",
                params={
                    'inc': 'url-rels',
                    'fmt': 'json'
                }
            )
            response.raise_for_status()
            data = response.json()
            
            urls = {}
            relations = data.get('relations', [])
            
            for relation in relations:
                if relation.get('type-id') == RELATIONSHIP_TYPES['bandcamp']:
                    urls['bandcamp'] = relation['url']['resource']
                elif relation.get('type-id') == RELATIONSHIP_TYPES['discogs']:
                    urls['discogs'] = relation['url']['resource']
                elif relation.get('type-id') == RELATIONSHIP_TYPES['wikidata']:
                    urls['wikidata'] = relation['url']['resource']
            
            return urls
        except Exception as e:
            self.log.debug(u"Failed to get artist URLs: {}", str(e))
            return {}


class ArtistInfo(object):
    """
    Contains information about an artist, like it's name, paths that point to
    its covers and the cover itself.
    """
    def __init__(self, name):
        self.name = name
        self.paths = set()
        self.cover = None
        self.extension = None
        self.remaining_paths = set()

    def add_path(self, path):
        """
        Adds a cover path to this artist.
        """
        self.paths.add(path)

    def get_write_paths(self, force):
        """
        If there are remaining paths set, only covers at those paths don't
        exist and need to be written. Otherwise all paths are returned. If
        force is set, all covers should be written again.
        """
        write_paths = self.paths

        if not force and self.remaining_paths:
            write_paths = self.remaining_paths

        return [path + "." + self.extension for path in write_paths]

    def __repr__(self):
        return "ArtistInfo<name=%s,paths=%r>" % (self.name, self.paths)


class FetchArtistPlugin(plugins.BeetsPlugin):
    """
    The fetchart plugin.
    """
    def __init__(self):
        super(FetchArtistPlugin, self).__init__()

        self._last_fm = pylast.LastFMNetwork(api_key=plugins.LASTFM_KEY)
        self._musicbrainz = MusicBrainzClient(self._log)

        self.config.add({
            COVER_NAME_KEY: "",
            'sources': ['bandcamp', 'discogs', 'wikipedia', 'lastfm'],  # priority order
            'discogs_token': ''  # Discogs personal access token
        })

        self._process_config()
        self._create_path_templates()

    def _process_config(self):
        self._cover_name = self.config[COVER_NAME_KEY].get().strip()
        if not self._cover_name:
            self._cover_name = None
        
        self._discogs_token = self.config['discogs_token'].get().strip()
        if not self._discogs_token:
            self._discogs_token = None

    def _create_path_templates(self):
        self._library_path = config["directory"].get()
        self._default_template = util.strip_template_path_suffix(
            config["paths"]["default"].get(), "$albumartist")
        self._singleton_template = util.strip_template_path_suffix(
            config["paths"]["singleton"].get(), "$artist")

    def commands(self):
        cmd = ui.Subcommand("fetchartist", help="download artist art")
        cmd.parser.add_option("-f", "--force", dest="force",
                              action="store_true", default=False,
                              help="force overwrite existing artist covers")
        cmd.parser.add_option("-q", "--query", dest="query_only",
                              action="store_true", default=False,
                              help="show missing artist art only (no downloading)")
        cmd.parser.add_option("-p", "--pretend", dest="pretend",
                              action="store_true", default=False,
                              help="pretend mode: show what would be fetched without saving")
        cmd.parser.set_usage("%%prog %s [QUERY]")

        def _func(lib, opts, args):
            query = ui.decargs(args)
            if query:
                # Convert user query to artist-only query
                artist_query = self._convert_to_artist_query(query)
                items = lib.items(artist_query)
                self._log.info(u'Query: {} -> {} items', ' '.join(query), len(items))
            else:
                items = lib.items()
                self._log.info(u'Processing all {} items in library', len(items))
            
            if opts.query_only:
                self._query_missing_art(items)
            else:
                self._fetch_artist(items, opts.force, opts.pretend)

        cmd.func = _func
        return [cmd]

    def _query_missing_art(self, items):
        """Show artists that are missing cover art."""
        artist_infos = self._create_artist_infos(items)
        missing_artists = []
        
        for artist_info in artist_infos:
            has_cover = FetchArtistPlugin._check_for_existing_covers(artist_info)
            if not has_cover:
                missing_artists.append(artist_info.name)
        
        if missing_artists:
            ui.print_(ui.colorize('text_error', 'Artists missing cover art:'))
            for artist in sorted(missing_artists):
                ui.print_(f'  {artist}')
            ui.print_(ui.colorize('text_highlight_minor', f'\nTotal: {len(missing_artists)} artists missing cover art'))
        else:
            ui.print_(ui.colorize('text_success', 'All artists have cover art'))

    def _convert_to_artist_query(self, query_parts):
        """
        Convert user query to artist-only query.
        Ensures that queries only match on artist fields.
        """
        if not query_parts:
            return None
        
        # Join query parts and wrap in artist field constraints
        query_string = ' '.join(query_parts)
        
        # Check if query already contains field constraints
        if ':' in query_string:
            # Query already has field constraints, ensure they're artist-related
            # For now, pass through but could add validation here
            return query_string
        else:
            # Simple query, search in both artist and albumartist fields
            return f'artist:{query_string} albumartist:{query_string}'

    @staticmethod
    def _get_artist_from_item(item):
        """
        Returns an appropriate artist name for the given item. If the given item is
        part of an album, the albumartist, otherwise the artist is returned.
        """
        if item.singleton:
            return item.artist

        return item.albumartist

    def _get_cover_name(self, item):
        if self._cover_name:
            return self._cover_name

        return FetchArtistPlugin._get_artist_from_item(item)

    def _create_cover_path(self, item):
        if item.singleton:
            template = self._singleton_template
        else:
            template = self._default_template

        evaluated_template = item.evaluate_template(template)
        cover_name = self._get_cover_name(item)
        path = os.path.join(evaluated_template, cover_name)

        return os.path.join(self._library_path, beetsutil.sanitize_path(path))

    def _create_artist_infos(self, items):
        artist_infos = dict()

        for item in items:
            # compilations don't need artist covers
            if item.comp:
                continue

            artist = FetchArtistPlugin._get_artist_from_item(item)

            artist_info = artist_infos.get(artist)
            if artist_info is None:
                artist_info = ArtistInfo(artist)
                artist_infos[artist] = artist_info

            artist_info.add_path(self._create_cover_path(item))

        return sorted(artist_infos.values(), key=lambda a: a.name)

    @staticmethod
    def _check_for_existing_covers(artist_info):
        existing_paths, missing_paths = util.find_existing_and_missing_files(artist_info.paths, FILE_TYPES)
        artist_info.remaining_paths = missing_paths

        # return false if there are no covers at all
        if not existing_paths:
            return False

        # return true when there are all covers
        if not missing_paths:
            return True

        # TODO ask the user if only some covers exist
        return False

    def _request_cover_from_bandcamp(self, artist_url):
        """Fetch artist cover from Bandcamp."""
        try:
            response = requests.get(artist_url, headers={"Accept-Language": "en-US, en;q=0.5"})
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            
            # Look for artist image in Bandcamp page with multiple strategies
            img_elem = None
            img_url = None
            
            # Strategy 1: Look for bio-pic images or header background images
            img_elem = (soup.find('img', {'class': 'bio-pic'}) or 
                       soup.find('div', {'class': 'header-new-background-image'}))
            
            # Strategy 2: Look for any large images that might be artist photos
            if not img_elem:
                # Look for images in the artist info area
                artist_section = soup.find('div', {'id': 'bio-container'}) or soup.find('div', {'class': 'bio'})
                if artist_section:
                    img_elem = artist_section.find('img')
            
            # Strategy 3: Look for the largest image on the page (likely artist photo)
            if not img_elem:
                all_imgs = soup.find_all('img', src=True)
                # Filter for actual artist images (not tiny icons)
                artist_imgs = []
                for img in all_imgs:
                    src = img.get('src', '')
                    if ('bcbits.com/img/a' in src and '_2.jpg' in src):
                        artist_imgs.append(img)
                
                if artist_imgs:
                    # Use the first artist image found
                    img_elem = artist_imgs[0]
            
            if img_elem:
                if img_elem.name == 'img':
                    img_url = img_elem.get('src')
                else:
                    # Handle background image style
                    style = img_elem.get('style', '')
                    match = re.search(r'url\(["\']?(.*?)["\']?\)', style)
                    if match:
                        img_url = match.group(1)
                    else:
                        return None
                
                if img_url:
                    # Try to get higher quality version if available
                    high_quality_url = img_url
                    if '_21.jpg' in img_url:
                        # Try to get the original (larger) version
                        high_quality_url = img_url.replace('_21.jpg', '_0.jpg')
                    
                    # Try the high quality version first
                    img_response = requests.get(high_quality_url, stream=True)
                    if img_response.status_code == 200:
                        content_type = img_response.headers.get('Content-Type')
                        if content_type in CONTENT_TYPES:
                            extension = CONTENT_TYPE_TO_EXTENSION_MAP[content_type]
                            self._log.info(u'Found Bandcamp image: {} (quality: {})', 
                                        high_quality_url, 'high' if high_quality_url != img_url else 'standard')
                            return (img_response, extension)
                    
                    # Fallback to original URL
                    img_response = requests.get(img_url, stream=True)
                    content_type = img_response.headers.get('Content-Type')
                    if content_type in CONTENT_TYPES:
                        extension = CONTENT_TYPE_TO_EXTENSION_MAP[content_type]
                        self._log.info(u'Found Bandcamp image: {} (quality: standard)', img_url)
                        return (img_response, extension)
        except Exception as e:
            self._log.debug(u"Bandcamp fetch failed: {}", str(e))
        return None
    
    def _request_cover_from_wikipedia(self, wikidata_url):
        """Fetch artist cover from Wikipedia using Wikidata entry."""
        try:
            # Extract Wikidata ID from URL (e.g., https://www.wikidata.org/wiki/Q7349)
            import re
            match = re.search(r'wikidata\.org/wiki/(Q\d+)', wikidata_url)
            if not match:
                return None
            
            wikidata_id = match.group(1)
            self._log.info(u'Using Wikidata ID: {}', wikidata_id)
            
            # Query Wikidata API to get Wikipedia image
            wikidata_api_url = "https://www.wikidata.org/w/api.php"
            wikidata_params = {
                'action': 'wbgetentities',
                'ids': wikidata_id,
                'format': 'json',
                'props': 'claims|sitelinks',
                'language': 'en'
            }
            
            headers = {
                'User-Agent': 'beets-fetchartist/1.0 (https://github.com/beetbox/beets)'
            }
            
            response = requests.get(wikidata_api_url, params=wikidata_params, headers=headers)
            response.raise_for_status()
            data = response.json()
            
            entities = data.get('entities', {})
            if wikidata_id not in entities:
                return None
            
            entity = entities[wikidata_id]
            claims = entity.get('claims', {})
            
            # Look for image (P18) or logo (P154) claims
            image_claims = []
            if 'P18' in claims:  # Image
                image_claims.extend(claims['P18'])
            if 'P154' in claims:  # Logo
                image_claims.extend(claims['P154'])
            
            if not image_claims:
                return None
            
            # Get the first image claim
            image_claim = image_claims[0]
            mainsnak = image_claim.get('mainsnak', {})
            datavalue = mainsnak.get('datavalue', {})
            
            if datavalue.get('type') != 'string':
                return None
            
            image_filename = datavalue.get('value', '')
            if not image_filename:
                return None
            
            # Get image info from Wikimedia Commons
            image_info_url = "https://commons.wikimedia.org/w/api.php"
            image_info_params = {
                'action': 'query',
                'format': 'json',
                'titles': f'File:{image_filename}',
                'prop': 'imageinfo',
                'iiprop': 'url|size|dimensions',
                'iiurlwidth': '1200'  # Get high resolution image
            }
            
            img_response = requests.get(image_info_url, params=image_info_params, headers=headers)
            img_response.raise_for_status()
            img_data = img_response.json()
            
            img_pages = img_data.get('query', {}).get('pages', {})
            for img_page_id, img_page in img_pages.items():
                if 'imageinfo' in img_page:
                    image_info = img_page['imageinfo'][0]
                    img_url = image_info.get('url', '')
                    
                    if img_url and img_url.endswith(('.jpg', '.jpeg', '.png')):
                        # Download the image with proper headers
                        download_headers = {
                            'User-Agent': 'beets-fetchartist/1.0 (https://github.com/beetbox/beets)',
                            'Referer': 'https://commons.wikimedia.org/'
                        }
                        download_response = requests.get(img_url, headers=download_headers, stream=True)
                        content_type = download_response.headers.get('Content-Type')
                        if content_type in CONTENT_TYPES:
                            extension = CONTENT_TYPE_TO_EXTENSION_MAP[content_type]
                            self._log.info(u'Found Wikipedia image via Wikidata: {}', img_url)
                            return (download_response, extension)
            
        except Exception as e:
            self._log.debug(u"Wikipedia/Wikidata fetch failed: {}", str(e))
        return None
    
    def _request_cover_from_discogs(self, artist_url):
        """Fetch artist cover from Discogs."""
        try:
            # Use headers that work with Discogs
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8"
            }
            
            # Add Discogs authorization token if configured
            if self._discogs_token:
                headers["Authorization"] = f"Discogs token={self._discogs_token}"
                self._log.info(u'Using Discogs personal access token')
            else:
                self._log.info(u'No Discogs token configured, using anonymous access')
            
            response = requests.get(artist_url, headers=headers)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            
            # Look for artist image in Discogs page with multiple strategies
            img_elem = None
            
            # Strategy 1: Look for specific Discogs artist image classes
            img_elem = (soup.find('img', {'class': 'artist_image'}) or 
                       soup.find('div', {'class': 'artist_image'}) or
                       soup.find('img', {'class': 'artist-avatar'}) or
                       soup.find('div', {'class': 'artist-avatar'}))
            
            # Strategy 2: Look for images with artist-related alt text
            if not img_elem:
                img_elem = soup.find('img', {'alt': lambda x: x and 'artist' in x.lower()})
            
            # Strategy 3: Look for any large image in the header area
            if not img_elem:
                header_section = soup.find('div', {'class': 'artist_header'}) or soup.find('header')
                if header_section:
                    img_elem = header_section.find('img')
            
            # Strategy 4: Look for the first reasonable-sized image (including discogs-images)
            if not img_elem:
                all_imgs = soup.find_all('img', src=True)
                for img in all_imgs:
                    src = img.get('src', '')
                    # Look for discogs-images or other artist images
                    if (src and ('discogs.com' in src or 'discogs-images' in src) and 
                        not any(skip in src.lower() for skip in ['icon', 'logo', 'flag', 'thumb', 'catalog-assets'])):
                        img_elem = img
                        break
            
            if img_elem:
                if img_elem.name == 'img':
                    img_url = img_elem.get('src')
                else:
                    # Handle background image style
                    style = img_elem.get('style', '')
                    match = re.search(r'url\(["\']?(.*?)["\']?\)', style)
                    if match:
                        img_url = match.group(1)
                    else:
                        return None
                
                if img_url:
                    # Discogs often has thumbnail URLs, try to get larger version
                    if '/discogs-images/' in img_url:
                        # Replace size parameters for larger image
                        img_url = re.sub(r'/R=\d+', '', img_url)
                        img_url = re.sub(r'/w=\d+', '', img_url)
                        img_url = re.sub(r'/h=\d+', '', img_url)
                        # Add size for larger image if not present
                        if not any(param in img_url for param in ['w=', 'h=']):
                            img_url = img_url.replace('/discogs-images/', '/discogs-images/R=1500/')
                    
                    img_response = requests.get(img_url, headers=headers, stream=True)
                    content_type = img_response.headers.get('Content-Type')
                    if content_type in CONTENT_TYPES:
                        extension = CONTENT_TYPE_TO_EXTENSION_MAP[content_type]
                        self._log.info(u'Found Discogs image: {} (quality: enhanced)', img_url)
                        return (img_response, extension)
        except Exception as e:
            self._log.debug(u"Discogs fetch failed: {}", str(e))
        return None

    def _request_cover_from_lastfm(self, artist_name):
        """Fallback to Last.fm for artist cover."""
        try:
            artist = self._last_fm.get_artist(artist_name)
            url = artist.get_url()
            
            if not url:
                return None
            
            headers = {"Accept-Language": "en-US, en;q=0.5"}
            results = requests.get(url, headers=headers)
            
            soup = BeautifulSoup(results.text, "html.parser")
            search = soup.find_all('div', class_='header-new-background-image')
            if not search:
                return None
            
            image = search[0]['style']
            cover = re.search(r'\(([^)]+)', image).group(1)
            cover = cover.replace('/ar0/', '/770x0/')
            cover = cover.replace('.jpg', '.png')
            response = requests.get(cover, stream=True)
            
            content_type = response.headers.get('Content-Type')
            if content_type in CONTENT_TYPES:
                extension = CONTENT_TYPE_TO_EXTENSION_MAP[content_type]
                self._log.info(u'Found Last.fm image: {} (quality: enhanced)', cover)
                return (response, extension)
        except Exception as e:
            self._log.debug(u"Last.fm fetch failed: {}", str(e))
        return None

    def _request_cover(self, artist_name):
        """Try to fetch artist cover from multiple sources in priority order."""
        sources = self.config['sources'].get()
        self._log.info(u'Trying sources in order: {}', ', '.join(sources))
        
        # First try MusicBrainz sources
        artist_mbid = self._musicbrainz.search_artist(artist_name)
        if artist_mbid:
            urls = self._musicbrainz.get_artist_urls(artist_mbid)
            self._log.info(u'Found MusicBrainz URLs: {}', ', '.join(urls.keys()))
            
            for source in sources:
                if source == 'bandcamp' and 'bandcamp' in urls:
                    self._log.info(u'Trying Bandcamp...')
                    result = self._request_cover_from_bandcamp(urls['bandcamp'])
                    if result:
                        self._log.info(u'Successfully fetched from Bandcamp')
                        return result
                elif source == 'discogs' and 'discogs' in urls:
                    self._log.info(u'Trying Discogs...')
                    result = self._request_cover_from_discogs(urls['discogs'])
                    if result:
                        self._log.info(u'Successfully fetched from Discogs')
                        return result
                elif source == 'wikipedia' and 'wikidata' in urls:
                    self._log.info(u'Trying Wikipedia via Wikidata...')
                    result = self._request_cover_from_wikipedia(urls['wikidata'])
                    if result:
                        self._log.info(u'Successfully fetched from Wikipedia')
                        return result
        else:
            self._log.info(u'No MusicBrainz entry found for: {}', artist_name)
        
        # Fallback to Last.fm if configured
        if 'lastfm' in sources:
            self._log.info(u'Trying Last.fm fallback...')
            result = self._request_cover_from_lastfm(artist_name)
            if result:
                self._log.info(u'Successfully fetched from Last.fm')
                return result
        
        self._log.info(u'No cover found from any source')
        return None

    def _fetch_cover(self, artist_info):
        result = self._request_cover(artist_info.name)
        if result is None:
            return False

        artist_info.cover, artist_info.extension = result
        return True

    def _write_covers(self, artist_info, force):
        for path in artist_info.get_write_paths(force):
            if not os.path.exists(os.path.dirname(path)):
                self._log.error('path: {}', path)
                return False

            self._log.debug(u"saving cover at '{}'".format(path))
            with open(path, "wb") as target:
                for chunk in artist_info.cover.iter_content(chunk_size=128):
                    target.write(chunk)

        return True

    def _update_cover(self, artist_info, force, pretend=False):
        all_exist = FetchArtistPlugin._check_for_existing_covers(artist_info)
        if force or not all_exist:
            if self._fetch_cover(artist_info):
                if pretend:
                    message = ui.colorize('text_highlight_minor', 'WOULD download artist cover (pretend mode)')
                elif self._write_covers(artist_info, force):
                    message = ui.colorize('text_success', 'artist cover found')
                else:
                    message = ui.colorize('text_error', 'path not found')
            else:
                message = ui.colorize('text_error', 'no artist cover found')
        else:
            if pretend:
                message = ui.colorize('text_highlight_minor', 'has artist cover (would skip in pretend mode)')
            else:
                message = ui.colorize('text_highlight_minor', 'has artist cover')

        self._log.info(u'{0}: {1}', artist_info.name, message)

    def _fetch_artist(self, items, force, pretend=False):
        artist_infos = self._create_artist_infos(items)
        for artist_info in artist_infos:
            self._update_cover(artist_info, force, pretend)
