import React from 'react';
import { Text, View } from 'react-native';
import { ExpandableRow, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { SettingsPage } from './SettingsView';

export const settingsAboutCopy = { title: 'About', copy: '' };

function format(template, values) {
  return String(template || '').replace(/\{(\w+)\}/g, (match, key) =>
    values[key] === undefined ? match : String(values[key]));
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
  const linkRow = (key, label, url, { detail, icon, tone } = {}) => <GroupedRow key={key} label={label}
    detail={detail} icon={icon} tone={tone} chevron palette={palette} {...link(url)} />;

  return <View><SettingsPage title={settingsAboutCopy.title} copy={settingsAboutCopy.copy} palette={palette} heading={heading}>
    {banner ? <RowGroup palette={palette}>
      <GroupedRow label={format(banner.updated, { tag: banner.releaseTag })} value={banner.dismiss}
        onPress={banner.onDismiss} palette={palette} />
    </RowGroup> : null}

    <RowGroup title="Floppy" headingLevel={3} palette={palette} note={overview.note}>
      <GroupedRow label={version.version} value={about.version || version.unavailable} palette={palette} />
      <GroupedRow label={version.commit} value={about.commit || version.unavailable} palette={palette} />
      {linkRow('sponsor', overview.support, about.sponsorUrl, { detail: overview.supportDetail })}
    </RowGroup>

    <View nativeID="whats-new">
      <RowGroup title={whatsNew.title} headingLevel={3} palette={palette}>
        {about.releases.map(release => <ExpandableRow key={release.tag} label={release.tag} palette={palette}
          summary={release.installed ? whatsNew.installed : release.newer ? whatsNew.newer : release.published}>
          <Lines palette={palette} lines={release.highlights?.length
            ? release.highlights.map(item => `• ${[item.title, item.text].filter(Boolean).join(': ')}`)
            : [whatsNew.noHighlights]} />
          {linkRow('page', whatsNew.releasePage, release.url)}
        </ExpandableRow>)}
        {about.releases.length ? null : <GroupedRow label={releasesLoading ? whatsNew.loading : whatsNew.empty} palette={palette} />}
        {linkRow('all', whatsNew.allReleases, about.releasesUrl)}
      </RowGroup>
    </View>

    {install ? <RowGroup title={installCopy.title} headingLevel={3} palette={palette}
      note={install.status || installCopy.note}>
      {install.onInstall ? <GroupedRow label={installCopy.install} tone="accent" disabled={install.busy}
        onPress={install.onInstall} palette={palette} /> : null}
      {install.platform === 'all' || install.platform === 'ios'
        ? <ExpandableRow key="ios" label={installCopy.iosTitle} palette={palette}>
          <Lines palette={palette} lines={(installCopy.iosSteps || []).map((step, i) => `${i + 1}. ${step}`)} />
        </ExpandableRow> : null}
      {install.platform === 'all' || install.platform === 'android'
        ? <ExpandableRow key="android" label={installCopy.androidTitle} palette={palette}>
          <Lines palette={palette} lines={(installCopy.androidSteps || []).map((step, i) => `${i + 1}. ${step}`)} />
        </ExpandableRow> : null}
      {linkRow('guide', installCopy.guideLink, about.guideUrl)}
    </RowGroup> : null}

    <RowGroup title={resources.title} headingLevel={3} palette={palette}>
      {about.resources.map(item => linkRow(item.url, item.label, item.url,
        { detail: item.description, icon: icons[item.icon] }))}
    </RowGroup>

    <RowGroup title={specs.title} headingLevel={3} palette={palette}>
      {about.specs.map(spec => spec.downloadName
        ? <ExpandableRow key={spec.label} label={spec.label} summary={spec.badge} palette={palette}>
          <GroupedRow label={specs.preview} accessibilityLabel={format(specs.previewLabel, { label: spec.label })}
            onPress={() => onPreview(spec)} palette={palette} />
          <GroupedRow label={specs.download} accessibilityLabel={format(specs.downloadLabel, { label: spec.label })}
            onPress={() => onDownload(spec)} palette={palette} />
          {linkRow('open', specs.open, spec.url)}
        </ExpandableRow>
        : linkRow(spec.label, spec.label, spec.url))}
    </RowGroup>

    <RowGroup title={attributions.title} headingLevel={3} palette={palette}>
      {about.attributions.map(item => linkRow(item.url, item.provider, item.url, { detail: item.media }))}
    </RowGroup>

    <RowGroup title={licenses.title} headingLevel={3} palette={palette}>
      {about.licenses.map(item => linkRow(item.url, item.subject, item.url, { detail: item.terms }))}
    </RowGroup>

    {cache}

    {/* Native only: clipboard and install live on their own screen there. */}
    {onOpenUtilities ? <RowGroup palette={palette}>
      <GroupedRow label="Clipboard and install" chevron onPress={onOpenUtilities} palette={palette} />
    </RowGroup> : null}
  </SettingsPage></View>;
}
