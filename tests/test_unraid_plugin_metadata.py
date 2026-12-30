import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN_README = ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic" / "README.md"
PLUGIN_MANIFEST = ROOT / "unraid-plugin" / "kms.mosaic.plg"
PLUGIN_BUILD = ROOT / "scripts" / "build_unraid_plugin.sh"
CONTAINER_BUILD = ROOT / "scripts" / "_container_build.sh"
MACOS_BUILD = ROOT / "scripts" / "macos_build_pkg.sh"
HOST_GPU_LIB_PATTERNS = [
    "libdrm*.so.*",
    "libgbm.so.*",
    "libEGL*.so.*",
    "libGLESv2.so.*",
    "libGL*.so.*",
    "libOpenGL.so.*",
    "libgallium*.so.*",
    "libX11*.so.*",
    "libXau.so.*",
    "libXdmcp.so.*",
    "libXext.so.*",
    "libxcb*.so.*",
    "libwayland*.so.*",
    "libxshmfence.so.*",
    "libpciaccess.so.*",
    "libLLVM*.so.*",
    "libSPIRV*.so.*",
    "libsensors.so.*",
    "libelf.so.*",
    "libedit.so.*",
    "libexpat.so.*",
    "libz.so.*",
    "libzstd.so.*",
    "liblzma.so.*",
    "libbz2.so.*",
    "libffi.so.*",
    "libncursesw.so.*",
    "libtinfo.so.*",
]


class UnraidPluginMetadataTests(unittest.TestCase):
    def test_packaged_plugin_readme_exists_for_installed_plugins_listing(self) -> None:
        text = PLUGIN_README.read_text(encoding="utf-8")

        self.assertIn("# KMS Mosaic", text)
        self.assertIn("pane layout editing", text)
        self.assertIn("live preview", text)

    def test_package_build_excludes_host_gpu_driver_stack(self) -> None:
        for script_path in (CONTAINER_BUILD, MACOS_BUILD):
            with self.subTest(script=script_path.name):
                text = script_path.read_text(encoding="utf-8")
                for lib_pattern in HOST_GPU_LIB_PATTERNS:
                    self.assertIn(lib_pattern, text)
                self.assertIn("never ship the host GPU driver stack", text)
                self.assertIn('"$LIBDIR"/libEGL*.so*', text)
                self.assertIn('"$LIBDIR"/libxcb*.so*', text)
                self.assertIn('"$LIBDIR"/libexpat.so*', text)
                self.assertIn('rm -f "$LIBDIR"/libdrm*.so*', text)

    def test_plugin_install_removes_stale_packaged_gl_libraries(self) -> None:
        text = PLUGIN_MANIFEST.read_text(encoding="utf-8")

        for lib_pattern in HOST_GPU_LIB_PATTERNS:
            install_cleanup_pattern = lib_pattern.replace(".so.*", ".so*")
            self.assertIn(f"/usr/local/lib/kms_mosaic/{install_cleanup_pattern}", text)

    def test_plugin_bundle_keeps_web_wrapper_executable(self) -> None:
        text = PLUGIN_BUILD.read_text(encoding="utf-8")

        self.assertIn('"$STAGE/usr/local/bin/kms_mosaic_web"', text)


    def test_plugin_version_file_matches_release_version(self) -> None:
        root = pathlib.Path(__file__).resolve().parents[1]
        plugin_version = root / "unraid-plugin/package-root/usr/local/emhttp/plugins/kms.mosaic/VERSION"
        self.assertEqual(plugin_version.read_text().strip(), (root / "VERSION").read_text().strip())

    def test_plugin_downloads_packages_from_the_versions_github_release(self) -> None:
        version = (ROOT / "VERSION").read_text().strip()
        manifest = PLUGIN_MANIFEST.read_text()
        release = f"https://github.com/ChronoStriker1/KMS_Mosaic/releases/download/{version}"
        self.assertIn(f"<URL>{release}/kms.mosaic-{version}.tgz</URL>", manifest)
        self.assertIn(f"<URL>{release}/kms_mosaic-{version}-x86_64-1.txz</URL>", manifest)
        self.assertNotIn("/main/dist/", manifest)
        self.assertIn(f"###{version}\n", manifest)

    def test_plugin_remove_uninstalls_compositor_package(self) -> None:
        manifest = PLUGIN_MANIFEST.read_text(encoding="utf-8")
        remove_block = manifest[manifest.index('Method="remove"'):]
        self.assertIn("removepkg kms_mosaic", remove_block)

    def test_macos_build_script_forwards_strip_bin_to_container(self) -> None:
        text = MACOS_BUILD.read_text(encoding="utf-8")
        self.assertIn('-e STRIP_BIN="${STRIP_BIN:-0}"', text)

    def test_package_bundles_libva_new_enough_for_current_mesa(self) -> None:
        for name in ("macos_build_pkg.sh", "_container_build.sh"):
            src = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn("LIBVA_VERSION=2.24.1", src, name)
            self.assertIn('sha256sum -c -', src, name)
            self.assertIn('install -m0755 "$LIBVA_BUILD/build/va/$lib.so.2" "$LIBDIR/$lib.so.2"', src, name)
            self.assertIn("for needed in libmpv.so.2 libvterm.so.0; do", src, name)

    def test_package_builds_against_libmpv_with_dmabuf_modifier_support(self) -> None:
        self.assertIn('BASE_IMAGE="${BASE_IMAGE:-debian:trixie}"', MACOS_BUILD.read_text(encoding="utf-8"))

    def test_packaged_launcher_limits_malloc_arenas(self) -> None:
        for name in ("macos_build_pkg.sh", "_container_build.sh"):
            src = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn('export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-4}"', src, name)

    def test_makefile_rebuilds_binary_when_headers_change(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("HDR = $(wildcard src/*.h)", makefile)
        self.assertIn("$(BIN): $(SRC) $(HDR)", makefile)


if __name__ == "__main__":
    unittest.main()
