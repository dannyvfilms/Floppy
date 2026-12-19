const { withEntitlementsPlist, withInfoPlist, withXcodeProject } = require('@expo/config-plugins');
const { iosSigning } = require('./iosSigning');

// A shared file needs a separate build-file entry for each Xcode target.
function addSourceToTarget(project, path, target) {
  const references = project.pbxFileReferenceSection();
  const reference = Object.entries(references).find(([key, value]) =>
    !key.endsWith('_comment') && value.path?.replace(/^"|"$/g, '') === path);
  if (!reference) {
    project.addSourceFile(path, { target });
    return;
  }
  const phase = project.pbxSourcesBuildPhaseObj(target);
  const buildFiles = project.pbxBuildFileSection();
  if (phase.files.some(file => buildFiles[file.value]?.fileRef === reference[0])) return;
  const file = {
    fileRef: reference[0], basename: path.split('/').pop(), group: 'Sources',
    target, uuid: project.generateUuid(),
  };
  project.addToPbxBuildFileSection(file);
  project.addToPbxSourcesBuildPhase(file);
}

// The extension uses the same Swift content state and intent as the app module.
module.exports = function withNowPlaying(config) {
  const signing = iosSigning();
  const bundle = config.ios.bundleIdentifier;
  const group = `group.${bundle}`;
  config = withInfoPlist(config, mod => {
    mod.modResults.NSSupportsLiveActivities = true;
    mod.modResults.FLOPPY_SURFACE_PUSH = signing.push ? 'YES' : 'NO';
    if (signing.group) mod.modResults.FLOPPY_APP_GROUP = group;
    else delete mod.modResults.FLOPPY_APP_GROUP;
    return mod;
  });
  config = withEntitlementsPlist(config, mod => {
    if (signing.push) mod.modResults['aps-environment'] = process.env.FLOPPY_APS_ENVIRONMENT || 'development';
    else delete mod.modResults['aps-environment'];
    const groups = new Set(mod.modResults['com.apple.security.application-groups'] || []);
    if (signing.group) groups.add(group);
    else groups.delete(group);
    if (groups.size) mod.modResults['com.apple.security.application-groups'] = [...groups];
    else delete mod.modResults['com.apple.security.application-groups'];
    return mod;
  });
  return withXcodeProject(config, mod => {
    const project = mod.modResults;
    const name = 'NowPlayingWidget';
    const existing = project.findTargetKey(name);
    const target = existing ? { uuid: existing } : project.addTarget(name, 'app_extension', name, `${bundle}.${name}`);
    if (!existing) {
      project.addBuildPhase([], 'PBXSourcesBuildPhase', 'Sources', target.uuid);
      project.addBuildPhase([], 'PBXFrameworksBuildPhase', 'Frameworks', target.uuid);
      project.addBuildPhase([], 'PBXResourcesBuildPhase', 'Resources', target.uuid);
    }
    const shared = [
      '../modules/now-playing/ios/PlaybackSurfaceState.swift',
      '../modules/now-playing/ios/PlaybackSurfaceIntent.swift',
    ];
    // LiveActivityIntent executes in the app process and must be in the app target.
    for (const file of shared) {
      addSourceToTarget(project, file, project.getFirstTarget().uuid);
      addSourceToTarget(project, file, target.uuid);
    }
    addSourceToTarget(project, '../modules/now-playing/widget/NowPlayingWidget.swift', target.uuid);
    const logo = '../modules/now-playing/widget/FloppySurfaceLogo.png';
    const hasLogo = Object.entries(project.pbxFileReferenceSection()).some(([key, value]) =>
      !key.endsWith('_comment') && value.path?.replace(/^\"|\"$/g, '') === logo);
    if (!hasLogo) project.addResourceFile(logo, { target: target.uuid });
    const configurations = project.pbxXCBuildConfigurationSection();
    const nativeTarget = project.pbxNativeTargetSection()[target.uuid];
    const list = project.pbxXCConfigurationList()[nativeTarget.buildConfigurationList];
    for (const entry of list.buildConfigurations) {
      const settings = configurations[entry.value].buildSettings;
      Object.assign(settings, {
        INFOPLIST_FILE: '"../modules/now-playing/widget/Info.plist"',
        CODE_SIGN_ENTITLEMENTS: signing.group ? '"../modules/now-playing/widget/NowPlayingWidget.entitlements"' : '""',
        FLOPPY_APP_GROUP: signing.group ? `"${group}"` : '""',
        IPHONEOS_DEPLOYMENT_TARGET: '16.4',
        SWIFT_VERSION: '5.0',
        TARGETED_DEVICE_FAMILY: '"1,2"',
        APPLICATION_EXTENSION_API_ONLY: 'YES',
        GENERATE_INFOPLIST_FILE: 'NO',
      });
    }
    return mod;
  });
};
