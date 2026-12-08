FROM i.anatase.org/base:stable AS builder

# Upstream packaging snapshot; update deliberately after a successful test.
ARG TESSEL_REF=f5aa02cf99ebc715b35ecb63d243f27bd736ccab
RUN dnf -y install git rpm-build rpmdevtools dnf5-plugins redhat-rpm-config \
    && dnf clean all
COPY build-tessel.sh /usr/local/bin/build-tessel.sh
RUN bash /usr/local/bin/build-tessel.sh

FROM i.anatase.org/base:stable

# Install only native RPMs built in the first stage.
COPY --from=builder /out/ /tmp/tessel-rpms/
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

# Anatase template cleanup.
RUN rm -rf /var && mkdir -p /var/tmp
