{
  lib,
  buildHomeAssistantComponent,
  home-assistant,
}:
let
  manifest = lib.importJSON ../custom_components/pikvm/manifest.json;
  inherit (home-assistant) python3Packages;
in
buildHomeAssistantComponent {
  owner = "pschmitt";
  domain = "pikvm";
  inherit (manifest) version;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = ../custom_components;
  };

  dependencies = [
    python3Packages.asyncssh
  ];

  meta = {
    description = "Home Assistant custom component: PiKVM";
    homepage = "https://github.com/pschmitt/homeassistant-pikvm";
    changelog = "https://github.com/pschmitt/homeassistant-pikvm/releases";
    license = lib.licenses.gpl3Only;
    platforms = lib.platforms.linux;
  };
}
