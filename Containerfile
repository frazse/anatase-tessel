ARG BASE_IMAGE=i.anatase.org/base:stable
FROM ${BASE_IMAGE}

# Install only native RPMs built in the first stage.
COPY .tessel-rpms/*.rpm /tmp/tessel-rpms/
RUN dnf -y install /tmp/tessel-rpms/*.rpm \
    && rm -rf /tmp/tessel-rpms \
    && dnf clean all

# If PDF4QT is unavailable, the meta RPM can install Fedora Papers instead.
# Give the upstream PDF default a fallback without replacing user settings.
RUN if grep -Fqx 'application/pdf=io.github.JakubMelka.Pdf4qt.Pdf4QtViewer.desktop;' /usr/share/applications/tessel-mimeapps.list; then \
        sed -i 's|^application/pdf=io\.github\.JakubMelka\.Pdf4qt\.Pdf4QtViewer\.desktop;$|application/pdf=io.github.JakubMelka.Pdf4qt.Pdf4QtViewer.desktop;org.gnome.Papers.desktop;|' /usr/share/applications/tessel-mimeapps.list; \
    fi

# Enable Tessel's own greetd-based login manager.
RUN systemctl enable --force tessel-login.service \
    && systemctl set-default graphical.target \
    && rpm -q tessel-meta tessel-wc xdg-desktop-portal-tessel \
    && test -x /usr/bin/tessel-wc \
    && test -x /usr/lib/tessel/tessel-session-launch

# GTK 4.24 and Tessel both bind the background-effect protocol. Disable GTK's
# binding only in the affected Tessel services; Tessel's own blur stays enabled.
RUN for unit in tessel-dock tessel-shell tessel-notifications; do \
        test -f "/usr/lib/systemd/user/$unit.service" && \
        install -d "/usr/lib/systemd/user/$unit.service.d" && \
        printf '%s\n' '[Service]' 'Environment=GDK_WAYLAND_DISABLE=ext_background_effect_manager_v1' \
            > "/usr/lib/systemd/user/$unit.service.d/90-gtk-background-effect.conf" || exit 1; \
    done

# Use the stock Anatase launcher marks before the dock starts. Keep user overrides.
COPY branding/tessel-dock-branding /usr/libexec/anatase-tessel/tessel-dock-branding
RUN chmod 0755 /usr/libexec/anatase-tessel/tessel-dock-branding \
    && sh -n /usr/libexec/anatase-tessel/tessel-dock-branding \
    && test -s /usr/share/icons/breeze-dark/places/48/start-here.svg \
    && test -s /usr/share/icons/breeze/places/48/start-here.svg \
    && printf '%s\n' '[Service]' 'ExecStartPre=-/usr/libexec/anatase-tessel/tessel-dock-branding' \
        > /usr/lib/systemd/user/tessel-dock.service.d/95-anatase-branding.conf

# One-way Game Mode handoff from the authenticated Tessel session.
COPY gamemode/tessel-session-launch /usr/libexec/anatase-tessel/tessel-session-launch
COPY gamemode/return-to-gamemode /usr/bin/return-to-gamemode
COPY gamemode/return-to-gamemode.desktop /usr/share/applications/return-to-gamemode.desktop
RUN chmod 0755 /usr/libexec/anatase-tessel/tessel-session-launch /usr/bin/return-to-gamemode \
    && chmod 0644 /usr/share/applications/return-to-gamemode.desktop \
    && test -x /usr/bin/anatase-gamemode-session \
    && grep -Fx 'Exec=/usr/lib/tessel/tessel-session-launch' /usr/share/wayland-sessions/tessel.desktop \
    && sed -i 's|^Exec=/usr/lib/tessel/tessel-session-launch$|Exec=/usr/libexec/anatase-tessel/tessel-session-launch|' /usr/share/wayland-sessions/tessel.desktop \
    && bash -n /usr/libexec/anatase-tessel/tessel-session-launch /usr/bin/return-to-gamemode \
    && desktop-file-validate /usr/share/applications/return-to-gamemode.desktop

# Native upstream XTEST/EIS; retain a compatibility launcher for migrated desktop files.
COPY steam-input/steam-input-autofix.py /usr/libexec/anatase-tessel/steam-input-autofix.py
COPY steam-input/steam-tessel /usr/bin/steam-tessel
COPY steam-input/steam-launcher-integration.py /usr/libexec/anatase-tessel/steam-launcher-integration.py
COPY steam-input/steam-tessel.desktop /usr/share/applications/steam-tessel.desktop
COPY steam-input/tessel-steam-input.service /usr/lib/systemd/user/tessel-steam-input.service
COPY steam-input/tessel-steam-input.desktop /etc/xdg/autostart/tessel-steam-input.desktop
RUN chmod 0755 /usr/bin/steam-tessel \
    && bash -n /usr/bin/steam-tessel \
    && python3 -m py_compile /usr/libexec/anatase-tessel/steam-input-autofix.py \
    && rm -rf /usr/libexec/anatase-tessel/__pycache__ \
    && mkdir -p /tmp/tessel-desktop-validation \
    && sed 's/^OnlyShowIn=Tessel;$/OnlyShowIn=X-Tessel;/' /usr/share/applications/steam-tessel.desktop > /tmp/tessel-desktop-validation/steam-tessel.desktop \
    && sed 's/^OnlyShowIn=Tessel;$/OnlyShowIn=X-Tessel;/' /etc/xdg/autostart/tessel-steam-input.desktop > /tmp/tessel-desktop-validation/tessel-steam-input.desktop \
    && desktop-file-validate /tmp/tessel-desktop-validation/*.desktop \
    && rm -rf /tmp/tessel-desktop-validation

# Keep optional metadata helper installed but do not autostart it: upstream resolves identities.
COPY steam-input/application-metadata.py /usr/libexec/anatase-tessel/application-metadata.py
COPY steam-input/tessel-application-metadata.service /usr/lib/systemd/user/tessel-application-metadata.service
RUN python3 -m py_compile /usr/libexec/anatase-tessel/application-metadata.py \
    && rm -rf /usr/libexec/anatase-tessel/__pycache__ \
    && python3 -c 'from gi.repository import Gio, GdkPixbuf'

# HHD must track our registry channel, not the upstream Anatase fallback.
ARG IMAGE_CHANNEL=latest
RUN install -d /usr/lib/systemd/system/hhd.service.d \
    && printf '%s\n' '[Service]' \
        "Environment=\"HHD_BOOTC_BRANCHES=${IMAGE_CHANNEL}:Latest\"" \
        "Environment=\"HHD_BOOTC_FALLBACK_IMG=ghcr.io/frazse/anatase-tessel:${IMAGE_CHANNEL}\"" \
        > /usr/lib/systemd/system/hhd.service.d/99-anatase-tessel-updates.conf

# Gamescope must start without inherited desktop display variables, including
# empty values left by D-Bus activation environment cleanup.
RUN install -d /usr/lib/systemd/user/anatase-gamemode.service.d \
    && printf '%s\n' '[Service]' \
        'UnsetEnvironment=DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET XAUTHORITY TESSEL_WC_PID' \
        > /usr/lib/systemd/user/anatase-gamemode.service.d/90-tessel-display-cleanup.conf

# Native UMU for standalone Proton games. Prefer the configured RPM repos;
# otherwise use the official, checksum-pinned Python zipapp (not an fc44 RPM).
RUN if ! command -v umu-run >/dev/null 2>&1; then \
        if dnf -y install umu-launcher; then \
            echo "Installed UMU from configured repositories"; \
        else \
            dnf -y install python3 curl tar bubblewrap xorg-x11-server-Xwayland \
                vulkan-loader vulkan-loader.i686 mesa-vulkan-drivers mesa-vulkan-drivers.i686 \
                glibc.i686 libgcc.i686 libstdc++.i686 libxcrypt-compat libxcrypt-compat.i686 && \
            mkdir -p /tmp/umu-release /usr/share/licenses/umu-launcher && \
            curl --fail --location --retry 3 -o /tmp/umu-release/umu.tar https://github.com/Open-Wine-Components/umu-launcher/releases/download/1.4.4/umu-launcher-1.4.4-zipapp.tar && \
            echo 'eb590691841f7fad3fc3ad8fd5db4ccb87849fe7948e62b28ece7a4ee48cc851  /tmp/umu-release/umu.tar' | sha256sum --strict -c - && \
            tar -xf /tmp/umu-release/umu.tar -C /tmp/umu-release --strip-components=1 && \
            install -Dm755 /tmp/umu-release/umu-run /usr/bin/umu-run && \
            curl --fail --location --retry 3 -o /tmp/umu-release/LICENSE https://raw.githubusercontent.com/Open-Wine-Components/umu-launcher/cf3d1b107147480c447ffbfb3f789dc74335074c/LICENSE && \
            echo '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986  /tmp/umu-release/LICENSE' | sha256sum --strict -c - && \
            install -m644 /tmp/umu-release/LICENSE /usr/share/licenses/umu-launcher/LICENSE && \
            rm -rf /tmp/umu-release || exit 1; \
        fi; \
    fi && umu-run --version && dnf clean all

# Read-only diagnostic utility for investigating the installed session.
COPY diagnostics/anatase-tessel-doctor /usr/bin/anatase-tessel-doctor
RUN chmod 0755 /usr/bin/anatase-tessel-doctor \
    && bash -n /usr/bin/anatase-tessel-doctor \
    && anatase-tessel-doctor --help

# Anatase template cleanup.
RUN rm -rf /var && mkdir -p /var/tmp
