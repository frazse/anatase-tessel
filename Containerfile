ARG BASE_IMAGE=i.anatase.org/base:stable
FROM ${BASE_IMAGE}

# Install only native RPMs built in the first stage.
COPY .tessel-rpms/*.rpm /tmp/tessel-rpms/
RUN dnf -y install /tmp/tessel-rpms/*.rpm \
    && rm -rf /tmp/tessel-rpms \
    && dnf clean all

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

# HHD must track our registry channel, not the upstream Anatase fallback.
RUN install -d /usr/lib/systemd/system/hhd.service.d \
    && printf '%s\n' '[Service]' \
        'Environment="HHD_BOOTC_BRANCHES=latest:Latest"' \
        'Environment="HHD_BOOTC_FALLBACK_IMG=ghcr.io/frazse/anatase-tessel:latest"' \
        > /usr/lib/systemd/system/hhd.service.d/99-anatase-tessel-updates.conf

# Anatase template cleanup.
RUN rm -rf /var && mkdir -p /var/tmp
