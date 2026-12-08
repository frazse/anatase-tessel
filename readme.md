# Anatase Tessel (experimental)

An x86_64 bootc image combining the KDE-free [Anatase stable base](https://github.com/anatase-org/template) with [Tessel Desktop](https://github.com/GloriousEggroll/tessel-desktop).

## Design

- Keep Anatase's kernel, graphics stack and handheld support.
- Rebuild Tessel's upstream Fedora RPM specs on the same base as the final image. Do not enable Nobara's Fedora 44 repositories on Fedora 45.
- Install Tessel system-wide, including the compositor, login manager, settings, applications and portal.
- Build tools and source files stay in the builder stage.
- The upstream packaging snapshot is pinned by `TESSEL_REF` in `Containerfile.rpms`. Each spec also pins its own source revision.

## Build

Enable Actions on this fork if necessary, then run **Actions → Build Custom Image → Run workflow** on main. Pushes to main also trigger a build. The first compilation may take a long time. CI caches compiled RPMs by the immutable Anatase base digest, runner architecture, and SHA-256 of the RPM builder, packaging pin and build scripts. Changes limited to final image configuration reuse the packages; a base or builder change creates a fresh cache. A successful build publishes:

```
ghcr.io/frazse/anatase-tessel:latest
```

Check the package visibility/access before deploying on a host. Do not switch to this image until the build is green.

## Test on an existing Anatase installation

Back up important data and keep the previous deployment available. If the image is publicly accessible:

```bash
sudo bootc switch ghcr.io/frazse/anatase-tessel:latest
sudo reboot
```

To return to the original image, select the previous deployment at boot or use:

```bash
sudo bootc switch i.anatase.org/anatase:stable
sudo reboot
```

For a local container build (not in a Space):

```bash
base=i.anatase.org/base:stable
digest=$(skopeo inspect --no-tags --format '{{.Digest}}' "docker://$base")
sudo bash prepare-rpms.sh "${base%:stable}@$digest"
sudo podman build --pull=always --squash --build-arg "BASE_IMAGE=${base%:stable}@$digest" -t localhost/anatase-tessel:latest .
```

## Validation status

Experimental, not yet boot-tested. Fedora 45 dependencies and compilation must pass CI first. Test Tessel login, Wayland session, audio, Bluetooth, screen sharing, GPU acceleration, suspend/resume, touchscreen and controller support before daily use.

The base retains Steam Game Mode components, but Tessel login/session integration, return-to-game-mode shortcuts, autologin and monitor mirroring/hotplug restoration are not validated. Switching from KDE can also make previously stored KWallet secrets unavailable to the new desktop.

Upstream template and Tessel licensing remain with their respective projects.
