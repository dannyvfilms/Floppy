import React from 'react';
import { Text, View } from 'react-native';
import { Badge } from '../../../frontend/ui/Badge';
import { detailSecondaryModel } from '../../../frontend/ui/detailSecondaryModel';
import { palette, spacing } from '../theme';
import { getActiveAuthSession } from '../data/authSession';
import {
  detailArtworkUri,
  detailHeaderText,
  detailSynopsisFromPayload,
  episodeActionPath,
  needsDetailGallery,
  normalizeApiIdentity,
  resolveServerUrl,
  selectedDetailField,
  selectedDetailGallery,
  trackingEntriesFromPayload,
  visibleProviderChips,
} from '../data/detailTransportCore';
import { formatUserDate, loadDatePreferences } from '../data/userDate';
import { detailEndpoint, detailGalleryEndpoint, identityFromDetailItem } from './detailIdentity.mjs';
import { loadAlbumWithTracks, loadShowWithEpisodes } from './detailLoads.mjs';
import { scoreChipsFromPayload, trackingFactsFromPayload, viewerRatingFromPayload } from './detailActions.mjs';

export const surface = {
  id: 'DETAIL',
  status: 'partial',
  title: 'Structured detail pages',
  where: 'Film, show, anime, game, book, comic, podcast, video and music detail pages',
  note: 'Expo uses the shared native detail composition with provider-backed data, permission-aware tracking state and media-specific sections. Browser pages remain server-owned. Runtime and accessibility evidence is tracked per platform.',
};

const labels = {
  altTitle: 'Show alternative title',
  publicView: 'Public view',
  readMore: 'Read more',
  showLess: 'Show less',
  noSynopsis: 'No synopsis available.',
};

const detailPalette = {
  background: palette.background,
  surface: palette.surface,
  surfaceStrong: palette.surfaceStrong,
  border: palette.border,
  text: palette.text,
  textSecondary: palette.textSecondary,
  textMuted: palette.textMuted,
  accent: palette.accent,
  accentStrong: palette.accentStrong,
  accentContrast: '#ffffff',
  link: '#818cf8',
  danger: palette.danger,
  placeholder: palette.surfaceStrong,
};

function asList(value) {
  if (Array.isArray(value)) return value.filter(Boolean);
  return value ? [value] : [];
}

function toDisplay(value) {
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  if (value && typeof value === 'object') {
    if (value.value != null && value.label) return `${value.label}: ${value.value}`;
    return value.name || value.title || value.label || value.provider_name || value.person || value.character || '';
  }
  return '';
}

function section(id, title, values) {
  const items = asList(values).map(toDisplay).filter(Boolean);
  if (!items.length) return null;
  return {
    id,
    title,
    body: <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm }}>
      {items.map((label, index) => <Badge key={`${label}-${index}`} label={label} tone="outline"
        palette={{ outline: { color: palette.textSecondary, borderColor: palette.surfaceMuted, borderWidth: 1 } }} />)}
    </View>,
  };
}

function musicCard(record, href, kind) {
  if (!record?.id || !(record.name || record.title)) return null;
  const title = record.name || record.title;
  const key = `${kind}-${record.id}`;
  return {
    key,
    model: {
      cardKey: key,
      mediaType: kind,
      shape: 'square',
      href,
      image: { src: record.image || record.cover || record.artwork || null, fallback: '', source: 'primary' },
      title,
      altTitle: null,
      statusChip: null,
      cornerChips: [],
      titleLinks: [],
      progressBar: null,
      lines: record.release_date ? [{ join: 'plain', parts: [{ text: String(record.release_date).slice(0, 4) }]}] : [],
      rating: null,
      ratingEditable: false,
      actions: null,
      identity: null,
    },
  };
}

function mapPeople(rows, isCast) {
  return (rows || []).map(person => ({
    ...(person && typeof person === 'object' ? person : { name: String(person || '') }),
    person_id: person.personId || person.person_id,
    imageUrl: person.imageUrl || person.image || person.image_url || person.profile_path || '',
    name: person.name || person.person || (isCast ? person.actor : '') || person.title || '',
    role: person.role || (isCast ? person.character : '') || person.job || '',
    image: person.image || person.image_url || person.profile_path || '',
  }));
}

function detailFromProviderPayload(payload, item, identity) {
  const publicView = Boolean(identity?.publicView || payload?.public_view || payload?.read_only);
  const facts = trackingFactsFromPayload(payload);
  const capabilities = payload?.capabilities || {};
  const canTrack = capabilities.can_track;
  const canUpdate = capabilities.can_update;
  const request = getActiveAuthSession()?.request;
  const key = payload?.identity || identity;
  const keyMediaType = key?.mediaType || key?.media_type;
  const keyMediaId = key?.mediaId || key?.media_id;
  const routeMediaType = key?.parent_media_type || keyMediaType;
  const seasonNumber = key?.season_number ?? key?.seasonNumber;
  const episodeNumber = key?.episode_number ?? key?.episodeNumber;
  const detailParams = new URLSearchParams();
  if (identity.episodePage != null) detailParams.set('episode_page', String(identity.episodePage));
  if (seasonNumber != null) {
    detailParams.set('detail_type', keyMediaType);
    detailParams.set('season_number', String(seasonNumber));
  }
  if (episodeNumber != null) {
    detailParams.set('detail_type', keyMediaType);
    detailParams.set('episode_number', String(episodeNumber));
  }
  const detailQuery = detailParams.size ? `?${detailParams.toString()}` : '';
  const baseRoute = keyMediaType && routeMediaType && key?.source && keyMediaId
    ? `/api/v1/media/${encodeURIComponent(routeMediaType)}/${encodeURIComponent(key.source)}/${encodeURIComponent(keyMediaId)}/`
    : null;
  const actionPath = baseRoute ? `${baseRoute}${detailQuery}` : null;
  const episodeWatchPath = keyMediaType === 'episode' && routeMediaType === 'tv'
    ? episodeActionPath({ source: key.source, mediaId: keyMediaId, seasonNumber, episodeNumber }, 'watch')
    : null;
  const updatePath = keyMediaType === 'season' && seasonNumber != null && baseRoute
    ? `${baseRoute}${encodeURIComponent(seasonNumber)}/`
    : actionPath;

  const primaryArt = keyMediaType === 'episode' && payload?.metadata_active_fields?.includes('episode_thumbnail') ? 'episode_thumbnail' : 'poster';
  const server = getActiveAuthSession()?.serverUrl;
  const imageUri = (field, fallback) => detailArtworkUri(payload, field, fallback, server);
  return {
    identity: key,
    title: selectedDetailField(payload, 'title', payload?.title || item?.title || ''),
    altTitle: payload?.alt_title || '',
    subtitle: payload?.subtitle || '',
    seasonLabel: keyMediaType === 'season' ? (payload?.season_title || `Season ${seasonNumber}`) : '',
    seasonOptions: payload?.season_options || [],
    // Older anime responses identify grouped shows only by their season rows.
    usesSeasons: keyMediaType === 'tv' || (keyMediaType === 'anime' && (
      payload?.children?.grouped_anime ?? Boolean(payload?.children?.seasons?.length)
    )),
    parentIdentity: keyMediaType === 'season' ? { mediaType: routeMediaType, source: key.source, mediaId: keyMediaId } : null,
    ...detailHeaderText(payload?.activity_subtitle, payload?.media_details),
    publicView,
    publicList: identity.publicList,
    readOnly: Boolean(payload?.read_only),
    seerrConfigured: capabilities.can_request_seerr,
    trackingEntries: trackingEntriesFromPayload(payload),
    viewerRating: viewerRatingFromPayload(payload, publicView),
    artwork: {
      src: imageUri(primaryArt, payload?.artwork?.src || item?.image?.src || item?.image || ''),
      aspect: payload?.artwork?.aspect || 'poster',
      backdrop: imageUri('backdrop', payload?.artwork?.backdrop || ''),
      logo: imageUri('logo', payload?.artwork?.logo || ''),
      gallery: selectedDetailGallery(payload, payload?.artwork?.gallery || null),
      gallerySupported: Boolean(payload?.artwork?.gallery_supported),
    },
    facts,
    synopsis: detailSynopsisFromPayload(payload),
    labels,
    palette: detailPalette,
    sections: [],
    scoreChips: visibleProviderChips(scoreChipsFromPayload(payload), payload?.rating_visibility, key?.source),
    relatedSections: payload?.related_sections || [],
    people: {
      cast: mapPeople(payload?.people?.cast, true),
      crew: mapPeople(payload?.people?.crew, false),
    },
    children: payload?.children ? {
      kind: payload.children.kind,
      seasons: payload.children.seasons || [],
      episodes: payload.children.kind === 'episode' ? payload.children.episodes || [] : [],
      issues: payload.children.kind === 'issue' ? payload.children.episodes || [] : [],
      nextPage: payload.children.next_page,
      nextLabel: payload.children.next_label,
    } : null,
    details: payload?.media_details || {},
    secondary: detailSecondaryModel(payload, { formatDate: formatUserDate }),
    youtubeWatchPath: payload.youtube_watch_pending
      ? detailEndpoint({ mediaType: identity.mediaType, source: identity.source, mediaId: identity.mediaId }) : null,
    providers: payload?.providers || [],
    linkSections: payload?.link_sections || [],
    gameLengths: payload?.game_lengths || null,
    bookFormats: payload?.book_formats || [],
    providerGroups: payload?.providers || {},
    actions: canTrack && actionPath && request ? {
      primary: {
        label: 'Add to library',
        tone: 'primary',
        onPress: async () => request(`/api/v1/media/${encodeURIComponent(keyMediaType)}/`, {
          method: 'POST',
          json: {
            source: key.source,
            media_id: keyMediaId,
            status: 'Planning',
            ...(key.season_number != null ? { season_number: key.season_number } : {}),
          },
        }),
      },
    } : canUpdate && actionPath && request ? {
      items: [{
        label: keyMediaType === 'episode'
          ? payload?.tracking?.status === 'Completed' ? 'Mark unwatched' : 'Mark watched'
          : payload?.tracking?.status === 'Completed' ? 'Mark in progress' : 'Mark completed',
        tone: 'surface',
        onPress: async () => keyMediaType === 'episode' && episodeWatchPath
          ? request(episodeWatchPath, { method: payload?.tracking?.status === 'Completed' ? 'DELETE' : 'POST' })
          : request(updatePath, {
            method: 'PATCH',
            json: { status: payload?.tracking?.status === 'Completed' ? 'In progress' : 'Completed' },
          }),
      }],
    } : null,
  };
}

function fromMusicPayload(payload, item, kind, publicView = false) {
  const tracker = publicView ? null : payload.tracker || null;
  const name = payload.name || payload.title || item?.title || '';
  const fields = [
    payload.artist_name ? { label: 'Artist', value: payload.artist_name } : null,
    payload.release_date ? { label: 'Release date', value: payload.release_date } : null,
    payload.release_type ? { label: 'Format', value: payload.release_type } : null,
    tracker?.status ? { label: 'Status', value: tracker.status } : null,
    tracker?.score != null ? { label: 'Your score', value: tracker.score } : null,
  ].filter(Boolean);
  const albums = asList(payload.albums);
  const tracks = asList(payload.tracks);
  const sections = [
    section('genres', 'Genres', payload.genres),
  ].filter(Boolean);
  const artistId = payload.artist_id || payload.artist?.id || payload.id;
  const albumId = payload.album_id || payload.id;
  const relatedSections = [];
  if (kind === 'artist' && albums.length) {
    relatedSections.push({
      id: 'albums',
      label: 'Albums',
      items: albums.map(album => musicCard(album,
        `/details/music/artist/${encodeURIComponent(artistId)}/artist/album/${encodeURIComponent(album.id)}/album/`,
        'music')).filter(Boolean),
    });
  }
  if (kind === 'album' && tracks.length) {
    relatedSections.push({
      id: 'tracks',
      label: 'Tracks',
      items: tracks.map(track => musicCard(track,
        `/details/music/artist/${encodeURIComponent(artistId)}/artist/album/${encodeURIComponent(albumId)}/album/track/${encodeURIComponent(track.id)}/track/`,
        'music')).filter(Boolean),
    });
  }
  const request = getActiveAuthSession()?.request;
  const collectionPath = kind === 'artist'
    ? '/api/v1/music/artists/'
    : kind === 'show' ? '/api/v1/podcasts/shows/' : '/api/v1/music/albums/';
  const actionId = kind === 'artist' ? 'artist_id' : kind === 'show' ? 'show_id' : 'album_id';
  return {
    title: name,
    subtitle: payload.artist_name || '',
    artwork: { src: payload.image || '', aspect: kind === 'artist' ? 'square' : 'poster' },
    facts: fields,
    synopsis: { text: payload.description || '', previewLines: 3 },
    publicView,
    readOnly: publicView || !request,
    labels,
    palette: detailPalette,
    sections,
    relatedSections,
    actions: !publicView && !tracker && request && kind !== 'track' ? {
      primary: { label: `Track ${kind}`, tone: 'primary', onPress: () => request(collectionPath, { method: 'POST', json: { [actionId]: payload.id } }) },
    } : null,
  };
}

export function createDetailModelForItem(item) {
  return {
    title: item?.title || 'Detail unavailable',
    altTitle: '',
    subtitle: '',
    publicView: false,
    readOnly: true,
    artwork: { src: item?.image?.src || item?.image || '', aspect: 'poster' },
    facts: [],
    synopsis: null,
    labels,
    palette: detailPalette,
    actions: null,
    sections: [],
  };
}

export async function loadDetailModel(item, options = {}) {
  const identity = identityFromDetailItem(item);
  if (!identity) throw new Error('Open a detail from a media item or a Floppy detail link.');
  const request = options.request || getActiveAuthSession()?.request;
  if (typeof request !== 'function') throw new Error('Connect to your Floppy server to load this detail.');
  const datePreferences = loadDatePreferences(request);

  if (identity.musicKind) {
    if (identity.musicKind === 'artist') {
      const [artist] = await Promise.all([
        request(`/api/v1/music/artists/${encodeURIComponent(identity.musicId)}/`), datePreferences]);
      return fromMusicPayload(artist, item, 'artist', identity.publicView);
    }
    if (identity.musicKind === 'album') {
      // The album and its tracks load together; neither needs the other.
      const [[response, tracks]] = await Promise.all([loadAlbumWithTracks(request, identity.musicId), datePreferences]);
      return fromMusicPayload({ ...response, artist_id: identity.artistId, tracks: tracks.results || tracks }, item, 'album', identity.publicView);
    }
    const albumId = identity.albumId;
    if (!albumId) throw new Error('The track link does not include its album.');
    const [[album, tracks]] = await Promise.all([loadAlbumWithTracks(request, albumId), datePreferences]);
    const track = asList(tracks.results || tracks).find(value => String(value.id) === String(identity.musicId));
    if (!track) throw new Error('This track is no longer available in its album.');
    return fromMusicPayload({ ...track, artist_id: identity.artistId, album_id: albumId, artist_name: album.artist_name, release_date: album.release_date }, item, 'track', identity.publicView);
  }

  if (identity.podcastId) {
    // The show and its first episodes load together; neither needs the other.
    const [[response, episodes]] = await Promise.all([loadShowWithEpisodes(request, identity.podcastId), datePreferences]);
    return {
      ...fromMusicPayload({ ...response, name: response.title }, item, 'show', identity.publicView),
      synopsis: { text: response.description || '', previewLines: 3 },
      children: {
        kind: 'episode',
        seasons: [],
        episodes: asList(episodes.results || episodes).map((episode, index) => ({
          key: `podcast-episode-${episode.id || index}`,
          number: episode.episode_number || index + 1,
          identity: null,
          title: episode.title || episode.name || '',
          overview: episode.description || '',
          image: { src: episode.image || response.image || '', fallback: '' },
          dateLabel: episode.published || episode.release_date || '',
          runtime: episode.duration || '',
          actions: [],
        })),
      },
    };
  }

  const requestIdentity = {
    ...identity,
    publicView: Boolean(identity.publicView || options.publicView),
    episodePage: options.episodePage,
  };
  try {
    // Video detail selects stored artwork before requesting any supplemental gallery.
    // Game artwork still loads alongside its detail.
    const wantsGallery = options.gallery !== false;
    const mayHaveGallery = wantsGallery && requestIdentity.source === 'igdb' && requestIdentity.mediaType === 'game';
    const galleryRequest = mayHaveGallery
      ? request(detailGalleryEndpoint(requestIdentity)).then(result => {
        options.onGallery?.(result?.gallery);
        return result;
      }).catch(() => null) : null;
    const youtubeWatch = requestIdentity.mediaType === 'game' && !requestIdentity.publicView ? 'deferred' : undefined;
    const response = await request(detailEndpoint(requestIdentity, { youtubeWatch }));
    const resolvedIdentity = response?.identity ? normalizeApiIdentity(response.identity, {
      ...requestIdentity,
      mediaType: response.identity.parent_media_type || response.identity.media_type,
      detailType: response.identity.media_type,
    }) : requestIdentity;
    if (wantsGallery && needsDetailGallery(response)) {
      try {
        const gallery = galleryRequest ? await galleryRequest : await request(detailGalleryEndpoint(
          requestIdentity.floppyId ? resolvedIdentity : requestIdentity,
        ));
        response.artwork.gallery = gallery?.gallery || response.artwork.gallery;
        response.artwork.backdrop = response.artwork.backdrop
          || gallery?.gallery?.hero?.url
          || gallery?.gallery?.overview?.url
          || '';
        response.artwork.logo = response.artwork.logo
          || gallery?.gallery?.overview?.logo_url
          || gallery?.gallery?.hero?.logo_url
          || '';
      } catch {
        // The detail data remains useful if a provider gallery is unavailable.
      }
    }
    await datePreferences;
    const model = detailFromProviderPayload(response, item, resolvedIdentity);
    if (response?.floppy_id) {
      const serverUrl = getActiveAuthSession()?.serverUrl;
      const { floppy_id, floppy_kind, canonical_url, identity_actions, editions, relationships, watch_operation_id, source_records, source_records_more } = response;
      model.floppy = { floppy_id, floppy_kind, canonical_url, identity_actions, editions, relationships, watch_operation_id, source_records, source_records_more };
      Object.assign(model.floppy, {
        field_selection: response.field_selection && Object.fromEntries(Object.entries(response.field_selection).map(([key, row]) => [
          key, row.image_url ? { ...row, image_url: resolveServerUrl(row.image_url, serverUrl) } : row,
        ])),
        provider_ratings: response.provider_ratings,
        metadata_active_fields: response.metadata_active_fields, rating_visibility: response.rating_visibility,
        metadata_field_url_template: response.metadata_field_url_template,
      });
      if (Number.isInteger(response.watch_count)) model.floppy.watch_count = response.watch_count;
      if (response.source_available === false) {
        model.floppy.metadata_archived = true;
        model.floppy.unavailable_title = response.unavailable_title ?? response.title;
        if (Array.isArray(response.watches)) model.floppy.watches = response.watches;
        model.readOnly = true;
        model.identity = null;
      }
    }
    return model;
  } catch (error) {
    if (error?.status === 404 && !requestIdentity.floppyId && !/media not found/i.test(error?.message || '')) {
      throw new Error('This Floppy server needs an update to provide full detail pages.');
    }
    throw error;
  }
}
