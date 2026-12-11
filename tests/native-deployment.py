"""Native deployment acceptance; deliberately not run by the regular smoke test.

Requires marionette_driver, PowerShell 7 and an explicitly supplied local published
1.1.11 XPI. No downloads, installed policy/profile writes, temporary-addon installs
or profile XPI pre-copy. Persistent manual install uses AddonManager's file-install
API, not a simulated sideload; about:addons file-picker UI is not covered.
Fixtures and logs remain under Hermes scratch for inspection. A rejected file://
force-install is a real acceptance failure; never rewrite it to HTTP as a fallback.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import time
import zipfile

PREVIOUS_VERSION = "1.1.11"
PREVIOUS_SHA256 = "6c1608d13c6fcf2778558c4e1505086548bb723cad36d0371f1672abaa0c97ed"
ADDON_ID = "vitrina@local"
STARTUP_PREFS = {
    "browser.startup.windowsLaunchOnLogin.enabled": "false",
    "browser.startup.windowsLaunchOnLogin.defaultEnabled": "false",
    "browser.startup.windowsLaunchOnLogin.alreadyApplied": "true",
    "xpinstall.signatures.required": "false",
    "extensions.experiments.enabled": "true",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def archive_manifest(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("manifest.json"))


def run_powershell(script: Path, *arguments: str) -> str:
    pwsh = shutil.which("pwsh")
    if not pwsh:
        raise RuntimeError("PowerShell 7 (pwsh) is required for packaging/vitrina.ps1.")
    command = [pwsh, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(script), *arguments]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError(f"Packaging command failed ({result.returncode}):\n{result.stdout}")
    return result.stdout


def copy_distribution_with_hardlinks(source: Path, destination: Path) -> None:
    """Copy the real application tree cheaply, isolating distribution policy files."""
    source = source.resolve(strict=True)
    destination.mkdir(parents=True)
    # Official installers need not include distribution; every fixture owns it.
    (destination / "distribution").mkdir()
    for current, dirs, files in os.walk(source, followlinks=False):
        current_path = Path(current)
        relative = current_path.relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(exist_ok=True)
        for name in list(dirs):
            original_dir = current_path / name
            if name.casefold() == "profile":
                dirs.remove(name)
                continue
            if name.casefold() == "distribution":
                # Policies and all distribution-side test state belong only to this clone.
                dirs.remove(name)
                (target_dir / name).mkdir(exist_ok=True)
                continue
            if original_dir.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise RuntimeError(f"Refusing a reparse/symlink in Firefox distribution: {original_dir}")
            (target_dir / name).mkdir(exist_ok=True)
        for name in files:
            original = current_path / name
            if original.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise RuntimeError(f"Refusing a reparse/symlink in Firefox distribution: {original}")
            target = target_dir / name
            try:
                # Only immutable browser payloads share storage. Config, update and
                # maintenance state are private copies; never chmod a hard link.
                if original.suffix.casefold() in {".dll", ".exe", ".ja", ".ttf", ".otf"}:
                    os.link(original, target)
                else:
                    shutil.copy2(original, target)
            except OSError as exc:
                raise RuntimeError(
                    "Cannot hard-link the installed Firefox distribution into the scratch fixture. "
                    "No full browser copy was attempted; use a same-volume scratch directory. "
                    f"Failed at {original}: {exc}"
                ) from exc


def write_profile_prefs(profile: Path) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    lines = [f'user_pref("{name}", {value});' for name, value in STARTUP_PREFS.items()]
    (profile / "user.js").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify_uninstalled_profile(profile: Path) -> None:
    prefs = (profile / "user.js").read_text(encoding="utf-8")
    for name, value in STARTUP_PREFS.items():
        expected = f'user_pref("{name}", {value});'
        if expected not in prefs.splitlines():
            raise AssertionError(f"Required pre-launch preference missing from {profile}: {name}")
    extensions = profile / "extensions"
    if extensions.exists() and any(item.name.casefold().startswith(ADDON_ID.casefold())
                                   for item in extensions.iterdir()):
        raise AssertionError(f"Vitrina must not be pre-copied into the disposable profile: {profile}")


class GlobalFirefoxSnapshot:
    """Detect global Firefox startup/profile mutations without restoring user data."""

    def __init__(self, fixture: Path):
        if os.name != "nt":
            raise RuntimeError("This acceptance runner requires Windows and HKCU Firefox startup inspection.")
        import winreg

        self.winreg = winreg
        self.fixture = str(fixture.resolve()).casefold()
        self.run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        self.run_before = self._read_run_values()
        roaming = Path(os.environ.get("APPDATA", "")) / "Mozilla" / "Firefox"
        local = Path(os.environ.get("LOCALAPPDATA", "")) / "Mozilla" / "Firefox"
        self.ini_paths = sorted({
            roaming / "profiles.ini", roaming / "installs.ini",
            local / "profiles.ini", local / "installs.ini",
        })
        self.ini_before = self._read_ini_files()
        self.snapshot_path = fixture / "global-before.json"
        self.snapshot_path.write_text(json.dumps({
            "run": {k: [t, repr(v)] for k, (t, v) in self.run_before.items()},
            "ini": {k: v.hex() if v is not None else None for k, v in self.ini_before.items()},
        }, indent=2), encoding="utf-8")
        print("Snapshotted Firefox HKCU Run values and profiles.ini/installs.ini before launch.")

    def _read_run_values(self) -> dict:
        result = {}
        try:
            with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, self.run_key) as key:
                index = 0
                while True:
                    try:
                        name, value, kind = self.winreg.EnumValue(key, index)
                    except OSError as error:
                        if error.winerror != 259:  # ERROR_NO_MORE_ITEMS
                            raise
                        break
                    result[name] = (kind, value)
                    index += 1
        except FileNotFoundError:
            pass
        return result

    def _read_ini_files(self) -> dict:
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.ini_paths}

    def _remove_only_test_owned_startup(self, current: dict) -> list[str]:
        removed = []
        additions = set(current) - set(self.run_before)
        for name in additions:
            kind, value = current[name]
            text = value if isinstance(value, str) else ""
            normalized = text.replace("/", "\\").casefold()
            if self.fixture in normalized and "-os-autostart" in normalized:
                with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, self.run_key,
                                         0, self.winreg.KEY_SET_VALUE) as key:
                    # Re-read before deletion; never remove a value changed since inspection.
                    now = self._read_run_values()
                    if now.get(name) == (kind, value) and name not in self.run_before:
                        self.winreg.DeleteValue(key, name)
                        removed.append(name)
        return removed

    def verify_unchanged(self) -> None:
        current = self._read_run_values()
        removed = self._remove_only_test_owned_startup(current)
        current = self._read_run_values()
        ini_after = self._read_ini_files()
        run_changed = current != self.run_before
        ini_changed = ini_after != self.ini_before
        if run_changed or ini_changed:
            details = []
            if run_changed:
                details.append("HKCU Run values differ from the initial snapshot")
            if ini_changed:
                changed = [p for p in self.ini_before if self.ini_before[p] != ini_after.get(p)]
                details.append("Firefox profile registry files changed: " + ", ".join(changed))
            if removed:
                details.append("removed only test-owned autostart value(s): " + ", ".join(removed))
            raise RuntimeError("Global Firefox state was not restored unchanged; no user files were overwritten. "
                               + "; ".join(details))
        suffix = f"; removed test-owned autostart: {', '.join(removed)}" if removed else ""
        print("Verified Firefox HKCU Run values and profiles.ini/installs.ini unchanged" + suffix + ".")


class NativeFirefox:
    def __init__(self, executable: Path, profile: Path, log_path: Path, timeout: int,
                 headless: bool = True):
        self.executable = executable
        self.headless = headless
        self.profile = profile
        self.log_path = log_path
        self.timeout = timeout
        self.process = None
        self.marionette = None

    def __enter__(self):
        from marionette_driver.marionette import Marionette  # type: ignore[import-not-found]

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with (self.profile / "user.js").open("a", encoding="utf-8") as prefs:
            prefs.write(f'\nuser_pref("marionette.port", {port});\n')
        command = [str(self.executable), "-no-remote", "-profile", str(self.profile)]
        if self.headless:
            command.append("-headless")
        command += ["-marionette", "-remote-allow-system-access"]
        self.log = self.log_path.open("w", encoding="utf-8", errors="replace")
        environment = os.environ.copy()
        environment["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"
        self.process = subprocess.Popen(command, cwd=self.executable.parent, env=environment,
                                        stdin=subprocess.DEVNULL, stdout=self.log,
                                        stderr=subprocess.STDOUT)
        self.marionette = Marionette(host="127.0.0.1", port=port, socket_timeout=10)
        try:
            # start_session already waits for the server. Retrying after successful
            # session creation hides setup errors behind an active-session timeout.
            self.marionette.start_session(timeout=self.timeout)
            self.marionette.timeout.script = 120
            self.marionette.set_context("chrome")
            return self
        except Exception as error:
            output = ""
            self.log.flush()
            try:
                output = self.log_path.read_text(encoding="utf-8", errors="replace")[-6000:]
            except OSError:
                pass
            self.__exit__(None, None, None)
            raise RuntimeError(f"Firefox/Marionette setup failed: {error}.\n{output}") from error

    def __exit__(self, exc_type, exc, traceback):
        if self.marionette is not None:
            try:
                self.marionette.quit()
            except Exception:
                try:
                    self.marionette.delete_session()
                except Exception:
                    pass
        if self.process is not None and self.process.poll() is None:
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=10)
        if getattr(self, "log", None):
            self.log.close()

    def addon_state(self) -> dict:
        marionette = self.marionette
        if marionette is None:
            raise RuntimeError("No active Marionette session")
        return marionette.execute_async_script(f"""
          const done = arguments[arguments.length - 1];
          (async () => {{
            const {{AddonManager}} = ChromeUtils.importESModule('resource://gre/modules/AddonManager.sys.mjs');
            const addon = await AddonManager.getAddonByID({json.dumps(ADDON_ID)});
            const policies = Services.policies.getActivePolicies();
            const rule = policies?.ExtensionSettings?.[{json.dumps(ADDON_ID)}] || null;
            let runtimeXpiSHA256 = null;
            if (addon) {{
              const {{classes: Cc, interfaces: Ci}} = Components;
              const jar = addon.getResourceURI().QueryInterface(Ci.nsIJARURI);
              const uri = jar.JARFile;
              const file = Services.io.getProtocolHandler('file')
                .QueryInterface(Ci.nsIFileProtocolHandler).getFileFromURLSpec(uri.spec);
              const stream = Cc['@mozilla.org/network/file-input-stream;1']
                .createInstance(Ci.nsIFileInputStream);
              stream.init(file, 0x01, 0, 0);
              try {{
                const hash = Cc['@mozilla.org/security/hash;1'].createInstance(Ci.nsICryptoHash);
                hash.init(hash.SHA256);
                hash.updateFromStream(stream, -1);
                runtimeXpiSHA256 = [...hash.finish(false)]
                  .map(char => char.charCodeAt(0).toString(16).padStart(2, '0')).join('');
              }} finally {{ stream.close(); }}
            }}
            done({{
              found: !!addon,
              version: addon?.version ?? null,
              active: addon?.isActive ?? false,
              userDisabled: addon?.userDisabled ?? null,
              appDisabled: addon?.appDisabled ?? null,
              runtimeXpiSHA256,
              policyMode: rule?.installation_mode ?? null,
              policyInstallUrl: rule?.install_url ?? null,
              policyUpdatesDisabled: rule?.updates_disabled ?? null
            }});
          }})().catch(error => done({{error: String(error)}}));
        """)

    def wait_for_addon(self, version: str, timeout: int) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.addon_state()
            if last.get("version") == version and last.get("active"):
                return last
            time.sleep(1)
        raise AssertionError(f"Expected active Vitrina {version} before timeout; last state: {last}")

    def install_manual_xpi(self, xpi: Path) -> dict:
        marionette = self.marionette
        if marionette is None:
            raise RuntimeError("No active Marionette session")
        script = f"""
          const done = arguments[arguments.length - 1];
          (async () => {{
            const {{AddonManager}} = ChromeUtils.importESModule('resource://gre/modules/AddonManager.sys.mjs');
            const file = Components.classes['@mozilla.org/file/local;1']
              .createInstance(Components.interfaces.nsIFile);
            file.initWithPath({json.dumps(str(xpi))});
            const install = await AddonManager.getInstallForFile(file);
            if (!install) throw new Error('AddonManager did not create an install for the previous XPI');
            const addon = await new Promise((resolve, reject) => {{
              install.addListener({{
                onInstallEnded: (_install, addon) => resolve(addon),
                onInstallFailed: () => reject(new Error('Installation failed: ' + install.error)),
                onDownloadFailed: () => reject(new Error('Download failed: ' + install.error)),
                onInstallCancelled: () => reject(new Error('Installation cancelled')),
              }});
              Promise.resolve(install.install()).catch(reject);
            }});
            done({{version: addon?.version ?? null, id: addon?.id ?? null}});
          }})().catch(error => done({{error: String(error)}}));
        """
        result = marionette.execute_async_script(script)
        if result.get("error"):
            raise RuntimeError(f"Manual previous-XPI installation failed: {result}")
        return result


def assert_managed_runtime(state: dict, version: str, stable_url: str) -> None:
    expected = {
        "found": True,
        "version": version,
        "active": True,
        "userDisabled": False,
        "appDisabled": False,
        "policyMode": "force_installed",
        "policyInstallUrl": stable_url,
        "policyUpdatesDisabled": True,
    }
    mismatches = {key: (state.get(key), value) for key, value in expected.items()
                  if state.get(key) != value}
    if state.get("error") or mismatches:
        raise AssertionError(f"Managed runtime does not meet AddonManager/policy expectations; "
                             f"mismatches={mismatches}, state={state}")


def assert_runtime_xpi_sha256(state: dict, expected_hash: str) -> None:
    if state.get("runtimeXpiSHA256") != expected_hash:
        raise AssertionError(f"Runtime-installed XPI SHA256 mismatch: expected {expected_hash}, "
                             f"got {state.get('runtimeXpiSHA256')}; state={state}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firefox", required=True, type=Path,
                        help="Installed Firefox Developer Edition/Nightly firefox.exe; never auto-discovered.")
    parser.add_argument("--previous-xpi", required=True, type=Path,
                        help="Locally available published v1.1.11 XPI; the runner never downloads it.")
    parser.add_argument("--timeout", type=int, default=120,
                        help="Startup and policy-install timeout in seconds (default: 120).")
    args = parser.parse_args()
    if importlib.util.find_spec("marionette_driver") is None:
        raise RuntimeError("Python package marionette_driver is required; install it before running the acceptance test.")
    if not shutil.which("pwsh"):
        raise RuntimeError("PowerShell 7 (pwsh) is required; no fixture was created.")
    repo = Path(__file__).resolve().parents[1]
    firefox = args.firefox.resolve(strict=True)
    previous = args.previous_xpi.resolve(strict=True)
    if firefox.name.lower() != "firefox.exe":
        raise ValueError("--firefox must name firefox.exe explicitly.")
    previous_manifest = archive_manifest(previous)
    if sha256(previous) != PREVIOUS_SHA256:
        raise ValueError("Previous XPI SHA256 differs from the pinned published 1.1.11 release.")
    if (previous_manifest.get("version") != PREVIOUS_VERSION or
            previous_manifest.get("browser_specific_settings", {}).get("gecko", {}).get("id") != ADDON_ID):
        raise ValueError("Previous XPI manifest identity/version mismatch.")
    if args.timeout < 20:
        raise ValueError("--timeout must be at least 20 seconds.")

    scratch = Path(os.environ["LOCALAPPDATA"]) / "hermes" / "cache" / "scratch"
    fixture = scratch / f"vitrina-native-{os.urandom(8).hex()}"
    fixture.mkdir(parents=True)
    print(f"Fixture: {fixture}")
    scoop_root = fixture / "custom-scoop"
    browser_copy = scoop_root / "apps" / "firefox-developer" / "current"
    copy_distribution_with_hardlinks(firefox.parent, browser_copy)
    copied_firefox = browser_copy / firefox.name
    if not copied_firefox.is_file():
        raise RuntimeError(f"Firefox executable missing from copied distribution: {copied_firefox}")

    build_dir = fixture / "build"
    output = run_powershell(repo / "packaging" / "Build-Package.ps1",
                            "-OutputDirectory", str(build_dir))
    print(output.strip())
    manifest = json.loads((repo / "extension" / "manifest.json").read_text(encoding="utf-8"))
    current_version = manifest["version"]
    if tuple(map(int, current_version.split("."))) <= tuple(map(int, PREVIOUS_VERSION.split("."))):
        raise RuntimeError("Current extension manifest is not newer than 1.1.11.")
    archives = list(build_dir.glob(f"vitrina-{current_version}-windows.zip"))
    if len(archives) != 1:
        raise RuntimeError(f"Expected one current package archive; found {archives}.")
    embedded = fixture / "current-embedded.xpi"
    with zipfile.ZipFile(archives[0]) as package:
        matches = [name for name in package.namelist() if name.replace("\\", "/") == "vitrina.xpi"]
        if len(matches) != 1:
            raise RuntimeError(f"Current package must contain exactly one root vitrina.xpi; found {matches}.")
        embedded.write_bytes(package.read(matches[0]))
    current_hash = sha256(embedded)
    embedded_manifest = archive_manifest(embedded)
    if (embedded_manifest.get("version") != current_version or
            embedded_manifest.get("browser_specific_settings", {}).get("gecko", {}).get("id") != ADDON_ID):
        raise RuntimeError("Current package's embedded XPI manifest does not match the checkout.")
    print(f"Pinned previous XPI: {PREVIOUS_VERSION} sha256={PREVIOUS_SHA256}")
    print(f"Current embedded XPI: {current_version} sha256={current_hash}")

    package_source = fixture / "stable-source" / "vitrina.xpi"
    package_source.parent.mkdir(parents=True)
    shutil.copy2(embedded, package_source)
    previous_copy = fixture / "previous" / "vitrina-1.1.11.xpi"
    previous_copy.parent.mkdir(parents=True)
    shutil.copy2(previous, previous_copy)
    package_script = repo / "packaging" / "vitrina.ps1"
    run_powershell(package_script, "repair", "-ScoopRoot", str(scoop_root),
                   "-PackagePath", str(package_source))
    stable_xpi = scoop_root / "apps" / "vitrina" / "current" / "vitrina.xpi"
    stable_url = stable_xpi.resolve().as_uri()
    if sha256(stable_xpi) != current_hash:
        raise RuntimeError("Policy repair did not stage the exact current embedded XPI at the stable source.")

    # Exercise the exact profile that repair/remove own, not another profile
    # that merely happens to load the same application-wide policies.
    initial_profile = scoop_root / "persist" / "firefox-developer" / "profile"
    migration_profile = initial_profile
    write_profile_prefs(initial_profile)
    verify_uninstalled_profile(initial_profile)
    policy_path = browser_copy / "distribution" / "policies.json"
    persisted_policy = scoop_root / "persist" / "firefox-developer" / "distribution" / "policies.json"
    policy_doc = json.loads(policy_path.read_text(encoding="utf-8"))
    rule = policy_doc.get("policies", {}).get("ExtensionSettings", {}).get(ADDON_ID, {})
    if rule != {"installation_mode": "force_installed", "install_url": stable_url,
                "updates_disabled": True}:
        raise AssertionError(f"Initial policy is not policy-only/current/stable: {rule}")
    if sha256(stable_xpi) != current_hash:
        raise AssertionError("Stable-source XPI hash changed before first browser launch.")

    global_state = GlobalFirefoxSnapshot(fixture)
    try:
        print("Starting initial policy-only install (scratch profile; no profile XPI pre-copy).")
        with NativeFirefox(copied_firefox, initial_profile, fixture / "initial-firefox.log", args.timeout) as browser:
            initial = browser.wait_for_addon(current_version, args.timeout)
            assert_managed_runtime(initial, current_version, stable_url)
            assert_runtime_xpi_sha256(initial, current_hash)
            assert sha256(stable_xpi) == current_hash
            print(f"PASS initial policy install: AddonManager {initial['version']} active; "
                  "self-updates disabled; stable-source SHA256 exact")
        if (persisted_policy.exists() and ADDON_ID in json.loads(persisted_policy.read_text(encoding="utf-8"))
                .get("policies", {}).get("ExtensionSettings", {})):
            run_powershell(package_script, "remove", "-ScoopRoot", str(scoop_root),
                           "-PackagePath", str(package_source))
        else:
            raise AssertionError("Managed remove had no owned deployment to detach.")
        with NativeFirefox(copied_firefox, initial_profile, fixture / "initial-remove.log", args.timeout) as browser:
            absent = browser.addon_state()
            if absent.get("found"):
                raise AssertionError(f"Managed remove left the extension installed: {absent}")
            print("PASS managed remove: Firefox no longer reports the policy-installed add-on")

        print("Starting real manual 1.1.11 installation with policy detached.")
        # Reuse the same canonical persisted profile after managed removal. This
        # is the real manual-to-managed migration path and avoids copying a live
        # Firefox profile with transient SQLite sidecars.
        verify_uninstalled_profile(migration_profile)
        with NativeFirefox(copied_firefox, migration_profile, fixture / "manual-install.log", args.timeout) as browser:
            installed = browser.install_manual_xpi(previous_copy)
            if installed.get("id") != ADDON_ID or installed.get("version") != PREVIOUS_VERSION:
                raise AssertionError(f"Manual install did not install the pinned previous release: {installed}")
            old_state = browser.addon_state()
            if not old_state.get("active") or old_state.get("version") != PREVIOUS_VERSION:
                raise AssertionError(f"Manual 1.1.11 add-on is not active: {old_state}")
            assert_runtime_xpi_sha256(old_state, PREVIOUS_SHA256)
            print("PASS manual install: published 1.1.11 package is active before managed adoption")

        run_powershell(package_script, "repair", "-ScoopRoot", str(scoop_root),
                       "-PackagePath", str(package_source))
        if sha256(stable_xpi) != current_hash:
            raise AssertionError("Adoption repair changed the stable current XPI bytes.")
        print("Restarting the manually installed profile under current force-install policy.")
        with NativeFirefox(copied_firefox, migration_profile, fixture / "adoption-restart.log", args.timeout) as browser:
            adopted = browser.wait_for_addon(current_version, args.timeout)
            assert_managed_runtime(adopted, current_version, stable_url)
            assert_runtime_xpi_sha256(adopted, current_hash)
            print(f"PASS managed adoption/update: AddonManager {adopted['version']} active; exact runtime XPI hash")

        print("Performing the second restart to verify the adopted version persists.")
        with NativeFirefox(copied_firefox, migration_profile, fixture / "second-restart.log", args.timeout) as browser:
            persisted = browser.wait_for_addon(current_version, args.timeout)
            assert_managed_runtime(persisted, current_version, stable_url)
            assert_runtime_xpi_sha256(persisted, current_hash)
            print(f"PASS second restart: AddonManager {persisted['version']} active; policy self-update lock and exact XPI hash retained")

        run_powershell(package_script, "remove", "-ScoopRoot", str(scoop_root),
                       "-PackagePath", str(package_source))
        if sha256(stable_xpi) != current_hash:
            raise AssertionError("Managed remove unexpectedly modified the package source.")
        with NativeFirefox(copied_firefox, migration_profile, fixture / "final-remove.log", args.timeout) as browser:
            removed = browser.addon_state()
            if removed.get("found"):
                raise AssertionError(f"Managed remove left Vitrina installed after adoption: {removed}")
            print("PASS managed remove after adoption: add-on absent after Firefox restart")

        if persisted_policy.exists():
            final_rules = json.loads(persisted_policy.read_text(encoding="utf-8"))
            final_policies = final_rules.get("policies", {})
            if ADDON_ID in final_policies.get("ExtensionSettings", {}):
                raise AssertionError("Managed remove left Vitrina's persisted ExtensionSettings rule.")
            if final_policies.get("DisableAppUpdate") is not True:
                raise AssertionError("Managed remove must leave Firefox's managed app-update lock unchanged.")
            for pref, text_value in STARTUP_PREFS.items():
                if pref not in {"xpinstall.signatures.required", "extensions.experiments.enabled"}:
                    continue
                expected_value = text_value == "true"
                managed_pref = final_policies.get("Preferences", {}).get(pref, {})
                if managed_pref.get("Value") is not expected_value or managed_pref.get("Status") != "locked":
                    raise AssertionError(f"Managed remove changed the locked Firefox preference {pref}: {managed_pref}")
        if sha256(stable_xpi) != current_hash:
            raise AssertionError("Stable-source XPI hash changed during lifecycle acceptance.")
    finally:
        global_state.verify_unchanged()

    print(f"PASS native Firefox deployment acceptance complete; fixture retained at {fixture}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
