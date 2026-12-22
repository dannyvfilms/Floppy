// Keep the generated project and the native runtime on the same signing settings.
function iosSigning(env = process.env) {
  const team = env.FLOPPY_IOS_SIGNING || 'developer';
  const group = env.FLOPPY_IOS_APP_GROUP || 'enabled';
  if (!['personal', 'developer'].includes(team)) {
    throw new Error('FLOPPY_IOS_SIGNING must be personal or developer');
  }
  if (!['enabled', 'disabled'].includes(group) || (team === 'developer' && group === 'disabled')) {
    throw new Error('FLOPPY_IOS_APP_GROUP must be enabled, or disabled for personal signing');
  }
  return { push: team === 'developer', group: group === 'enabled' };
}

module.exports = { iosSigning };
