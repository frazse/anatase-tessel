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

# Anatase template cleanup.
RUN rm -rf /var && mkdir -p /var/tmp
