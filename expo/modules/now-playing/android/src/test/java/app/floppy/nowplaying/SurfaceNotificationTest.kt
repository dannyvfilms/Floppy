package app.floppy.nowplaying

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SurfaceNotificationTest {
  @Test fun promotesOnlyFreshManualCheckInsOnSupportedAndroid() {
    assertTrue(SurfaceNotification.shouldPromote(manualCheckIn = true, stale = false, sdk = 36))
    assertTrue(SurfaceNotification.shouldPromote(manualCheckIn = true, stale = false, sdk = 37))
    assertFalse(SurfaceNotification.shouldPromote(manualCheckIn = true, stale = false, sdk = 35))
    assertFalse(SurfaceNotification.shouldPromote(manualCheckIn = true, stale = true, sdk = 36))
    assertFalse(SurfaceNotification.shouldPromote(manualCheckIn = false, stale = false, sdk = 36))
  }
}
