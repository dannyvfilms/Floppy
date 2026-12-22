Pod::Spec.new do |s|
  s.name = 'NowPlayingSurface'
  s.version = '1.0.0'
  s.summary = 'Floppy Now Playing system surface'
  s.description = s.summary
  s.license = 'MIT'
  s.author = 'Floppy'
  s.homepage = 'https://github.com/dannyvfilms/floppy'
  s.platforms = { :ios => '16.4' }
  s.swift_version = '5.9'
  s.source = { :git => 'https://github.com/dannyvfilms/floppy.git' }
  s.static_framework = true
  s.dependency 'ExpoModulesCore'
  s.source_files = '**/*.swift'
  s.exclude_files = 'PlaybackSurfaceIntent.swift'
  s.pod_target_xcconfig = { 'DEFINES_MODULE' => 'YES' }
end
