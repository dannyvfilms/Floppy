// Default for the poller's "is anyone looking?" where there is no screen, such
// as tests. Browsers use pollEnvironment.web.js, phones pollEnvironment.native.js.
export const pollEnvironment = { isActive: () => true, subscribe: () => () => {} };
