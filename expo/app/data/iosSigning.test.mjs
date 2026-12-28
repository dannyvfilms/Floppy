import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { iosSigning } = require('../../plugins/iosSigning.js');
const buildScript = fileURLToPath(new URL('../../../scripts/build-ios-personal.sh', import.meta.url));

test('iOS signing separates local activities from push entitlements', () => {
  assert.deepEqual(iosSigning({}), { push: true, group: true });
  assert.deepEqual(iosSigning({ FLOPPY_IOS_SIGNING: 'personal' }), { push: false, group: true });
  assert.deepEqual(iosSigning({ FLOPPY_IOS_SIGNING: 'personal', FLOPPY_IOS_APP_GROUP: 'disabled' }),
    { push: false, group: false });
  assert.throws(() => iosSigning({ FLOPPY_IOS_SIGNING: 'unknown' }));
  assert.throws(() => iosSigning({ FLOPPY_IOS_APP_GROUP: 'disabled' }));
});

test('Expo generates the expected entitlements and activity settings for each signing mode', () => {
  const cli = require.resolve('expo/bin/cli');
  const cwd = fileURLToPath(new URL('../../', import.meta.url));
  for (const [team, group, push, shared] of [
    ['personal', 'enabled', false, true],
    ['personal', 'disabled', false, false],
    ['developer', 'enabled', true, true],
  ]) {
    const result = spawnSync(process.execPath, [cli, 'config', '--type', 'introspect', '--json'], {
      cwd, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024,
      env: { ...process.env, FLOPPY_APP_ID: 'app.floppy', FLOPPY_IOS_SIGNING: team,
        FLOPPY_IOS_APP_GROUP: group, FLOPPY_APS_ENVIRONMENT: 'production',
        FLOPPY_GOOGLE_SERVICES_FILE: '' },
    });
    assert.equal(result.status, 0, result.stderr);
    const { infoPlist, entitlements } = JSON.parse(result.stdout)._internal.modResults.ios;
    assert.equal(infoPlist.NSSupportsLiveActivities, true);
    assert.equal(infoPlist.FLOPPY_SURFACE_PUSH, push ? 'YES' : 'NO');
    assert.equal(entitlements['aps-environment'], push ? 'production' : undefined);
    assert.equal(infoPlist.FLOPPY_APP_GROUP, shared ? 'group.app.floppy' : undefined);
    assert.deepEqual(entitlements['com.apple.security.application-groups'] ?? [], shared ? ['group.app.floppy'] : []);
  }
});

test('personal build retries only App Group provisioning failures', () => {
  const dir = mkdtempSync(join(tmpdir(), 'floppy-signing-test-'));
  try {
    const npx = join(dir, 'npx');
    const log = join(dir, 'calls');
    writeFileSync(npx, `#!/bin/sh
echo "$FLOPPY_IOS_SIGNING $FLOPPY_IOS_APP_GROUP $*" >> "$MOCK_LOG"
if [ "$2" = run:ios ] && [ "$FLOPPY_IOS_APP_GROUP" = enabled ]; then
  echo "$MOCK_ERROR"
  exit 65
fi
`);
    chmodSync(npx, 0o755);
    const run = error => spawnSync('bash', [buildScript, '--device', 'test-phone'], {
      encoding: 'utf8', env: { ...process.env, PATH: `${dir}:${process.env.PATH}`, MOCK_LOG: log,
        MOCK_ERROR: error, FLOPPY_IOS_APP_GROUP: 'enabled' },
    });
    assert.equal(run('Provisioning Profile does not support the App Groups capability.').status, 0);
    const calls = readFileSync(log, 'utf8');
    assert.match(calls, /personal enabled expo prebuild/);
    assert.match(calls, /personal disabled expo run:ios --device test-phone/);
    writeFileSync(log, '');
    assert.equal(run('A different signing error').status, 65);
    assert.doesNotMatch(readFileSync(log, 'utf8'), /personal disabled/);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('personal build clears the saved team so Expo can renew provisioning', () => {
  const dir = mkdtempSync(join(tmpdir(), 'floppy-signing-team-'));
  try {
    const script = join(dir, 'scripts', 'build-ios-personal.sh');
    const project = join(dir, 'expo', 'ios', 'Floppy.xcodeproj', 'project.pbxproj');
    mkdirSync(join(dir, 'scripts'));
    mkdirSync(join(project, '..'), { recursive: true });
    copyFileSync(buildScript, script);
    writeFileSync(project, 'CODE_SIGN_STYLE = Automatic;\n\t\tDEVELOPMENT_TEAM = "ABCDE12345";\n');
    writeFileSync(join(dir, 'npx'), '#!/bin/sh\n');
    chmodSync(join(dir, 'npx'), 0o755);
    const result = spawnSync('bash', [script], {
      encoding: 'utf8', env: { ...process.env, PATH: `${dir}:${process.env.PATH}` },
    });
    assert.equal(result.status, 0, result.stderr);
    assert.equal(readFileSync(project, 'utf8'), 'CODE_SIGN_STYLE = Automatic;\n');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
