// The Search transport core is shared with the web Custom Entry adapter, so it lives
// beside the shared presentation in frontend/ui. Native keeps this path.
export {
  createLocalSearchActions,
  createRemoteSearchActions,
  localResultFromMedia,
  localResultsFromPayload,
  onlineResultFromSearch,
  onlineResultsFromPayload,
  resultsQuery,
  searchBarFromPayload,
  searchBoxId,
  searchQuery,
  suggestionsFromPayload,
} from '../../../frontend/ui/searchTransportCore.js';
