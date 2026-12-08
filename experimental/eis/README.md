# Native Steam Input EIS integration (experimental)

Do not merge or publish this branch as a working input fix. The XWayland launcher
is deliberately not installed or selected by the image yet.

## Reproduction
On the ASUS Z13, the 2026 Steam Controller receiver generates normal relative
pointer and button events in firmware lizard mode (323 motion events in the
capture). With Steam running, the virtual Xbox gamepad exists and Steam has
uinput access, but no virtual pointer appears in libinput. Controller input
reaches XWayland applications, not native Wayland surfaces.

Xwayland is built with libei/liboeffis and supports -enable-ei-portal, but is
started without that option. The frontend RemoteDesktop interface advertises
ConnectToEIS, whereas the Tessel backend has no such method.

## Implementation milestones
1. Inspect the RPM source revision (the packaging checkout and spec Source0
   revision may differ). Implement EIS in the existing Tessel C portal, not
   by replacing its ScreenCast implementation.
2. First implement explicit user authorization for input-only Start requests:
   display the requesting app identity and requested keyboard/pointer access;
   deny on cancellation, timeout, or missing UI. Do not trust application-
   supplied labels alone, or automatically approve because the client is Steam.
   Restrict direct backend calls to the trusted portal frontend, and bind
   requests and sessions to their owner. Audit existing Notify methods too.
3. Add a libeis context with the fd backend per authorized, started session.
   Implement ConnectToEIS with the upstream backend D-Bus signature. Advertise
   only permitted capabilities. Dispatch on the existing portal event loop;
   do not spin, block, or use an unrestricted global uinput device.
4. Translate relative motion, buttons, scrolling and keycodes through the
   existing session-owned virtual pointer and keyboard; manage keymap and
   modifiers, frame ordering, device removal, disconnect and release held
   keys/buttons when closing or revoking a session. Absolute pointer support
   requires correct regions/scaling and must not be falsely advertised.
5. Enable the XWayland portal option only once this backend is operational.
   The launcher in this directory is a test prerequisite; the compositor
   supports WLR_XWAYLAND to select a wrapper without rebundling wlroots.
   Do not change the production launch environment before backend validation.
6. Build against Fedora/Anatase's actual libeis and portal versions; add
   pkgconfig(libeis-1.0) dependency to the RPM and Meson build, and run tests.
   Local environment does not currently have the Fedora RPM build container
   or required libeis headers. Use isolated CI and never push the test image
   to :latest.
7. Test accept/deny, session cleanup, XWayland and native Wayland cursor,
   keyboard and gamepad profiles, touchscreen, lock screen, screen sharing,
   multi-monitor scaling and Game Mode. Only promote after these pass.

## References
- https://github.com/ValveSoftware/steam-for-linux/issues/10814
- https://github.com/emersion/xdg-desktop-portal-wlr/issues/323
- https://libinput.pages.freedesktop.org/libei/api/group__libeis.html
- https://github.com/flatpak/xdg-desktop-portal/blob/main/data/org.freedesktop.impl.portal.RemoteDesktop.xml

Run `sh experimental/eis/check.sh` from an active Tessel session to collect
only the relevant capabilities and launch arguments.
