import { uiText } from './uiText';
import { Alert, Linking } from 'react-native';
import { MarkdownPreview as UniversalMarkdownPreview } from './MarkdownPreview.jsx';
import { nativeMarkdownHref } from './markdown';

function openLink(href) {
  const safe = nativeMarkdownHref(href);
  if (!safe) return;
  Linking.openURL(safe).catch(() => Alert.alert(uiText('Link could not be opened'), uiText('Please try again.')));
}

// Native platform entry. The explicit .jsx import avoids resolving back here.
export function MarkdownPreview(props) {
  return <UniversalMarkdownPreview {...props} onOpenLink={href => {
    openLink(href);
  }} canOpenLink={nativeMarkdownHref} />;
}
