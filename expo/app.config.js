const { expo } = require('./app.json');

module.exports = () => {
  const id = process.env.FLOPPY_APP_ID || expo.ios.bundleIdentifier;
  return {
    ...expo,
    ios: { ...expo.ios, bundleIdentifier: id },
    android: {
      ...expo.android,
      package: id,
      ...(process.env.FLOPPY_GOOGLE_SERVICES_FILE
        ? { googleServicesFile: process.env.FLOPPY_GOOGLE_SERVICES_FILE }
        : {}),
      permissions: [...expo.android.permissions, 'android.permission.POST_NOTIFICATIONS'],
    },
    plugins: [...expo.plugins, './plugins/withNowPlaying'],
  };
};
