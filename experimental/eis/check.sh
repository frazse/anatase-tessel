#!/bin/sh
# Run as the logged-in Tessel desktop user, not root.
set -eu
echo '=== XWayland command line ==='
ps -ww -C Xwayland -o args= || :
echo '=== XWayland EIS capability ==='
Xwayland -help 2>&1 | grep -Ei 'ei-portal|xtest' || :
echo '=== RemoteDesktop frontend ==='
busctl --user introspect org.freedesktop.portal.Desktop \
    /org/freedesktop/portal/desktop org.freedesktop.portal.RemoteDesktop
echo '=== Tessel RemoteDesktop backend ==='
busctl --user introspect org.freedesktop.impl.portal.desktop.tessel \
    /org/freedesktop/portal/desktop org.freedesktop.impl.portal.RemoteDesktop
