import React from 'react';
import { Text, View } from 'react-native';
import { actionIcons } from '../ui/actionIcons';
import { ExpandableRow, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { SettingsPage } from './SettingsView';

export const settingsAboutCopy = { title: 'About', copy: '' };

function format(template, values) {
  return String(template || '').replace(/\{(\w+)\}/g, (match, key) =>
    values[key] === undefined ? match : String(values[key]));
}

// A build between releases is described as `tag-count-g<hash>`. The Commit row
// already shows the hash, so leaving it out keeps the version on one line.
function shortVersion(version, commit) {
  return commit ? version.replace(/-g[0-9a-f]{7,}(?=-dirty$|$)/, '') : version;
}

// Release highlights and install steps are reading text inside an opened row,
// so they wrap instead of being squeezed into a one-line row.
function Lines({ lines, palette }) {
  return <View style={{ gap: 8, paddingBottom: 12 }}>
    {lines.map((line, index) => <Text key={index} style={{ fontSize: 14, lineHeight: 20, color: palette.textSecondary }}>{line}</Text>)}
  </View>;
}

// About page: every section is one group of rows. Props only; the controller
// loads the data and the host supplies links, install and clipboard behaviour.
export function SettingsAboutView({
  about,
  labels = {},
  icons = {},
  link,
  releasesLoading = false,
  install = null,
  onPreview,
  onDownload,
  cache = null,
  onOpenUtilities,
  banner = null,
  heading = true,
  palette = {},
}) {
  const { overview = {}, whatsNew = {}, install: installCopy = {}, resources = {}, specs = {},
    attributions = {}, licenses = {}, version = {} } = labels;
  // A link row is a real anchor in the browser and opens the URL natively.
  const linkRow = (key, label, url, { detail, icon, image, tone } = {}) => <GroupedRow key={key} label={label}
    detail={detail} icon={icon} image={image} tone={tone} chevron palette={palette} {...link(url)} />;

  return <View><SettingsPage title={settingsAboutCopy.title} copy={settingsAboutCopy.copy} palette={palette} heading={heading}>
    {banner ? <RowGroup palette={palette}>
      <GroupedRow icon={actionIcons.bellRinging} label={format(banner.updated, { tag: banner.releaseTag })} value={banner.dismiss}
        onPress={banner.onDismiss} palette={palette} />
    </RowGroup> : null}

    <RowGroup title="Floppy" headingLevel={3} palette={palette} note={overview.note}>
      <GroupedRow icon={actionIcons.info} label={version.version} value={shortVersion(about.version || '', about.commit) || version.unavailable} palette={palette} />
      <GroupedRow icon={actionIcons.gitCommit} label={version.commit} value={about.commit || version.unavailable} palette={palette} />
      {linkRow('sponsor', overview.support, about.sponsorUrl,
        { detail: overview.supportDetail, icon: actionIcons.heart })}
    </RowGroup>

    <View nativeID="whats-new">
      <RowGroup title={whatsNew.title} headingLevel={3} palette={palette}>
        {about.releases.map(release => <ExpandableRow key={release.tag} icon={actionIcons.tag} label={release.tag} palette={palette}
          summary={release.installed ? whatsNew.installed : release.newer ? whatsNew.newer : release.published}>
          <Lines palette={palette} lines={release.highlights?.length
            ? release.highlights.map(item => `• ${[item.title, item.text].filter(Boolean).join(': ')}`)
            : [whatsNew.noHighlights]} />
          {linkRow('page', whatsNew.releasePage, release.url, { icon: actionIcons.externalLink })}
        </ExpandableRow>)}
        {about.releases.length ? null : <GroupedRow icon={actionIcons.tag} label={releasesLoading ? whatsNew.loading : whatsNew.empty} palette={palette} />}
        {linkRow('all', whatsNew.allReleases, about.releasesUrl, { icon: actionIcons.history })}
      </RowGroup>
    </View>

    {install ? <RowGroup title={installCopy.title} headingLevel={3} palette={palette}
      note={install.status || installCopy.note}>
      {install.onInstall ? <GroupedRow icon={actionIcons.download} label={installCopy.install} tone="accent" disabled={install.busy}
        onPress={install.onInstall} palette={palette} /> : null}
      {install.platform === 'all' || install.platform === 'ios'
        ? <ExpandableRow key="ios" icon={actionIcons.smartphone} label={installCopy.iosTitle} palette={palette}>
          <Lines palette={palette} lines={(installCopy.iosSteps || []).map((step, i) => `${i + 1}. ${step}`)} />
        </ExpandableRow> : null}
      {install.platform === 'all' || install.platform === 'android'
        ? <ExpandableRow key="android" icon={actionIcons.smartphone} label={installCopy.androidTitle} palette={palette}>
          <Lines palette={palette} lines={(installCopy.androidSteps || []).map((step, i) => `${i + 1}. ${step}`)} />
        </ExpandableRow> : null}
      {linkRow('guide', installCopy.guideLink, about.guideUrl, { icon: actionIcons.book })}
    </RowGroup> : null}

    <RowGroup title={resources.title} headingLevel={3} palette={palette}>
      {about.resources.map(item => linkRow(item.url, item.label, item.url,
        { detail: item.description, icon: icons[item.icon] }))}
    </RowGroup>

    <RowGroup title={specs.title} headingLevel={3} palette={palette}>
      {about.specs.map(spec => spec.downloadName
        ? <ExpandableRow key={spec.label} icon={actionIcons[spec.icon]} label={spec.label} summary={spec.badge} palette={palette}>
          <GroupedRow icon={actionIcons.eye} label={specs.preview} accessibilityLabel={format(specs.previewLabel, { label: spec.label })}
            onPress={() => onPreview(spec)} palette={palette} />
          <GroupedRow icon={actionIcons.download} label={specs.download} accessibilityLabel={format(specs.downloadLabel, { label: spec.label })}
            onPress={() => onDownload(spec)} palette={palette} />
          {linkRow('open', specs.open, spec.url, { icon: actionIcons.externalLink })}
        </ExpandableRow>
        : linkRow(spec.label, spec.label, spec.url, { icon: actionIcons[spec.icon] }))}
    </RowGroup>

    <RowGroup title={attributions.title} headingLevel={3} palette={palette}>
      {about.attributions.map(item => linkRow(item.url, item.provider, item.url,
        { detail: item.media, icon: actionIcons[item.icon], image: item.logo }))}
    </RowGroup>

    <RowGroup title={licenses.title} headingLevel={3} palette={palette}>
      {about.licenses.map(item => linkRow(item.url, item.subject, item.url,
        { detail: item.terms, icon: actionIcons.scale, image: item.logo }))}
    </RowGroup>

    {cache}

    {/* Native only: clipboard and install live on their own screen there. */}
    {onOpenUtilities ? <RowGroup palette={palette}>
      <GroupedRow icon={actionIcons.copy} label="Clipboard and install" chevron onPress={onOpenUtilities} palette={palette} />
    </RowGroup> : null}
  </SettingsPage></View>;
}
