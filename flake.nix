{
  description = "Nix-first workspace for music-manager";

  inputs = {
    flake-parts.url = "github:hercules-ci/flake-parts";
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    treefmt-nix.url = "github:numtide/treefmt-nix";
  };

  outputs =
    {
      self,
      flake-parts,
      nixpkgs,
      treefmt-nix,
      ...
    }@inputs:
    flake-parts.lib.mkFlake { inherit inputs; } {
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];

      imports = [ treefmt-nix.flakeModule ];

      flake = {
        nixosModules.music-manager = import ./nix/modules/music-manager.nix;
        nixosModules.default = self.nixosModules.music-manager;
      };

      perSystem =
        {
          pkgs,
          system,
          ...
        }:
        let
          treefmtEval = treefmt-nix.lib.evalModule pkgs ./treefmt.nix;
          python = pkgs.python314;
          traktor-nml-utils = python.pkgs.callPackage ./nix/packages/traktor-nml-utils.nix { };
          pioneer-usb = pkgs.callPackage ./nix/packages/pioneer-usb.nix { };
          music-manager = python.pkgs.buildPythonApplication {
            pname = "music-manager";
            version = "0.1.0";
            pyproject = true;
            src = pkgs.lib.cleanSource ./.;
            build-system = [ python.pkgs.hatchling ];
            dependencies = [
              traktor-nml-utils
              python.pkgs.mutagen
              python.pkgs.paramiko
              python.pkgs.pillow
              python.pkgs.typer
            ];
            makeWrapperArgs = [
              "--prefix"
              "PATH"
              ":"
              (pkgs.lib.makeBinPath [ pioneer-usb ])
            ];
            doCheck = false;
            meta = {
              description = "Traktor NML to M3U playlist sync tool";
              homepage = "https://github.com/Shrub24/music-manager";
              license = pkgs.lib.licenses.gpl3Plus;
              mainProgram = "music-manager";
            };
          };
        in
        {
          formatter = treefmtEval.config.build.wrapper;

          checks = {
            inherit pioneer-usb;
            formatting = treefmtEval.config.build.check self;

            module-eval =
              let
                evaled = nixpkgs.lib.nixosSystem {
                  inherit (pkgs) system;
                  modules = [
                    self.nixosModules.music-manager
                    {
                      fileSystems."/" = {
                        device = "/dev/null";
                        fsType = "ext4";
                      };
                      boot.loader.grub.devices = [ "nodev" ];

                      services.music-manager = {
                        enable = true;
                        package = music-manager;
                        supplementaryGroups = [ "media" ];
                        # Writable inside the build sandbox: the check runs the packaged refresh.
                        runsDir = "/tmp/music-manager-runs";
                        states.library.path = "/var/lib/playlist-sync/library.db";
                        jobs = {
                          ingest = {
                            action = "import";
                            state = "library";
                            format = "m3u";
                            m3u = {
                              library_root = "/mnt/music";
                              import_dir = "/mnt/playlists/import";
                            };
                            onSuccess = [
                              "itunes"
                              "engine"
                            ];
                            extraArgs = [ "--fail-on-warning" ];
                          };
                          itunes = {
                            action = "export";
                            state = "library";
                            format = "itunes";
                            itunes = {
                              output_file = "/mnt/playlists/iTunes Music Library.xml";
                              location_base = "file://localhost/M:/Music";
                            };
                            onFailure = [ "engine" ];
                          };
                          rekordbox = {
                            action = "export";
                            state = "library";
                            format = "rekordbox";
                            rekordbox = {
                              output_file = "/mnt/playlists/rekordbox.xml";
                              location_base = "file://localhost/M:/Music";
                            };
                          };
                          engine = {
                            action = "export";
                            state = "library";
                            format = "engine";
                            engine = {
                              database_path = "/mnt/engine/Engine Library/Database2/m.db";
                              track_path_prefix = "../Music";
                              managed_root = "Managed Engine Playlists";
                            };
                            extraArgs = [ "--dry-run" ];
                          };
                          external = {
                            action = "export";
                            state = "library";
                            format = "m3u";
                            configFile = "/etc/playlist-sync/config with % percent.toml";
                          };
                          reporting = {
                            action = "export";
                            state = "library";
                            format = "m3u";
                            m3u = {
                              library_root = "/mnt/music";
                              output_dir = "/mnt/playlists/report-out";
                            };
                            reportFile = "/var/lib/playlist-sync/reports/last run.json";
                          };
                        };
                        usb = {
                          sc6000 = {
                            library = "/mnt/engine/Engine Library";
                            output_dir = "/var/lib/playlist-sync/usb/sc6000";
                            state_dir = "/var/lib/playlist-sync/usb-state";
                            playlist_root = "Playlist Sync";
                            device = {
                              host = "192.168.0.203";
                              port = 2222;
                              user = "me";
                              key_file = "/var/lib/playlist-sync/.ssh/dj-usb";
                              known_hosts = "/var/lib/playlist-sync/.ssh/known_hosts";
                            };
                          };
                          buildOnly = {
                            library = "/mnt/engine/Engine Library";
                            output_dir = "/var/lib/playlist-sync/usb/build-only";
                            state_dir = "/var/lib/playlist-sync/usb-state";
                          };
                        };
                        refresh.dj = {
                          units = [
                            "music-manager-import@ingest.service"
                            "music-manager-usb-build@sc6000.service"
                          ];
                        };
                      };
                    }
                  ];
                };

                cfg = evaled.config.services.music-manager;
                services = evaled.config.systemd.services;
                ingest = services."music-manager-import@ingest";
                itunes = services."music-manager-export@itunes";
                rekordbox = services."music-manager-export@rekordbox";
                engine = services."music-manager-export@engine";
                external = services."music-manager-export@external";
                reporting = services."music-manager-export@reporting";
                usbBuild = services."music-manager-usb-build@sc6000";
                usbPush = services."music-manager-usb-push-sc6000@";
                refresh = services."music-manager-refresh-dj";
                refreshOk =
                  refresh.serviceConfig.User == "playlist-sync"
                  && nixpkgs.lib.hasInfix "build-report.json" (builtins.elemAt usbBuild.serviceConfig.ExecStart 1)
                  && nixpkgs.lib.hasInfix "music-manager-usb-build@sc6000.service" evaled.config.security.polkit.extraConfig;
                usbOk =
                  builtins.match ".*\"usb\" \"build\" \"--config\" .*" (
                    builtins.elemAt usbBuild.serviceConfig.ExecStart 1
                  ) != null
                  &&
                    builtins.match ".*\"usb\" \"push\" \"--config\" .* \"--root\" %I" usbPush.serviceConfig.ExecStart
                    != null
                  && usbPush.serviceConfig.User == "playlist-sync"
                  && builtins.hasAttr "music-manager-usb-build@buildOnly" services
                  && !(builtins.hasAttr "music-manager-usb-push-buildOnly@" services);
                importTemplate = services."music-manager-import@";
                exportTemplate = services."music-manager-export@";
                legacyAbsent =
                  !(builtins.hasAttr "store" cfg)
                  && !(builtins.hasAttr "import" cfg)
                  && !(builtins.hasAttr "export" cfg);
                # Force assertion booleans first and only interpolate messages of
                # failures: merged base assertions (e.g. filesystems) have messages
                # that crash on minimal fixtures, same shape as NixOS top-level.
                failedModuleMessages = nixpkgs.lib.concatMap (
                  assertion:
                  if assertion.assertion || !nixpkgs.lib.hasPrefix "services.music-manager" assertion.message then
                    [ ]
                  else
                    [ assertion.message ]
                ) evaled.config.assertions;
                negativeFixture = nixpkgs.lib.nixosSystem {
                  inherit (pkgs) system;
                  modules = [
                    self.nixosModules.music-manager
                    {
                      services.music-manager = {
                        enable = true;
                        package = music-manager;
                        states = {
                          one.path = "/var/lib/playlist-sync/one.db";
                          two.path = "/var/lib/playlist-sync/one.db";
                        };
                        jobs = {
                          cycleA = {
                            action = "import";
                            state = "one";
                            format = "m3u";
                            m3u = {
                              library_root = "/mnt/music";
                              import_dir = "/mnt/playlists/import";
                            };
                            onSuccess = [ "cycleB" ];
                            onFailure = [ "ghost" ];
                          };
                          cycleB = {
                            action = "export";
                            state = "one";
                            format = "m3u";
                            m3u = {
                              library_root = "/mnt/music";
                              output_dir = "/mnt/playlists/out";
                            };
                            onSuccess = [ "cycleA" ];
                          };
                          dupImport = {
                            action = "import";
                            state = "one";
                            format = "m3u";
                            m3u = {
                              library_root = "/mnt/music";
                              import_dir = "/mnt/playlists/import";
                            };
                          };
                          externalOverlap = {
                            action = "export";
                            state = "two";
                            format = "itunes";
                            configFile = "/etc/playlist-sync/config.toml";
                            itunes.output_file = "/tmp/overlap.xml";
                          };
                        };
                      };
                    }
                  ];
                };
                negativeMessages = nixpkgs.lib.concatMap (
                  assertion:
                  if assertion.assertion || !nixpkgs.lib.hasPrefix "services.music-manager" assertion.message then
                    [ ]
                  else
                    [ assertion.message ]
                ) negativeFixture.config.assertions;
                expectedNegativeMessages = [
                  "services.music-manager.states must use distinct store paths."
                  "services.music-manager.states allow at most one import job per state."
                  "services.music-manager.jobs.cycleA.onSuccess reaches a cycle."
                  "services.music-manager.jobs.cycleA.onFailure references a missing job."
                  "services.music-manager.jobs.cycleB.onSuccess reaches a cycle."
                  "services.music-manager.jobs.externalOverlap.configFile cannot be combined with selected-format generated settings."
                ];
                negativeOk =
                  nixpkgs.lib.all (msg: builtins.elem msg negativeMessages) expectedNegativeMessages
                  && negativeMessages == expectedNegativeMessages;
                identityOk =
                  importTemplate.serviceConfig.User == "playlist-sync"
                  && exportTemplate.serviceConfig.Group == "playlist-sync"
                  && importTemplate.serviceConfig.SupplementaryGroups == [ "media" ];
                fanOutOk =
                  ingest.unitConfig.OnSuccess == [
                    "music-manager-export@itunes.service"
                    "music-manager-export@engine.service"
                  ]
                  &&
                    itunes.unitConfig.OnFailure == [
                      "music-manager-export@engine.service"
                    ];
                execOk =
                  builtins.match ".*\"import\" \"--format\" \"m3u\" \"--config\" .* \"--fail-on-warning\"" (
                    builtins.elemAt ingest.serviceConfig.ExecStart 1
                  ) != null
                  &&
                    builtins.match ".*\"export\" \"--format\" \"engine\" \"--config\" .* \"--dry-run\"" (
                      builtins.elemAt engine.serviceConfig.ExecStart 1
                    ) != null
                  &&
                    builtins.match ".*\"export\" \"--format\" \"m3u\" \"--config\" \"/etc/playlist-sync/config with %% percent.toml\"" (
                      builtins.elemAt external.serviceConfig.ExecStart 1
                    ) != null;
                reportOk =
                  builtins.match ".*\"--report-file\" \"/var/lib/playlist-sync/reports/last run.json\"" (
                    builtins.elemAt reporting.serviceConfig.ExecStart 1
                  ) != null
                  &&
                    builtins.match ".*\"--report-file\".*" (builtins.elemAt ingest.serviceConfig.ExecStart 1) == null;
              in
              pkgs.runCommand "module-eval-test" { nativeBuildInputs = [ music-manager ]; } ''
                set -eu
                ${
                  if failedModuleMessages == [ ] then
                    ""
                  else
                    "echo 'FAIL: module assertions: ${nixpkgs.lib.concatStringsSep "; " failedModuleMessages}'; exit 1"
                }
                ${if negativeOk then "" else "echo 'FAIL: negative assertions'; exit 1"}
                ${if identityOk then "" else "echo 'FAIL: shared template identity'; exit 1"}
                ${if fanOutOk then "" else "echo 'FAIL: OnSuccess/OnFailure fan-out'; exit 1"}
                ${if execOk then "" else "echo 'FAIL: escaped job argv'; exit 1"}
                ${if reportOk then "" else "echo 'FAIL: reportFile argv escaping'; exit 1"}
                ${if usbOk then "" else "echo 'FAIL: USB build/push units'; exit 1"}
                ${if refreshOk then "" else "echo 'FAIL: refresh unit'; exit 1"}

                refresh_config=$(echo '${refresh.serviceConfig.ExecStart}' | sed 's/.*"--config" "\([^"]*\)".*/\1/')
                mkdir bin
                printf '#!/bin/sh\nexit 0\n' > bin/systemctl
                chmod +x bin/systemctl
                if ! PATH="$PWD/bin:$PATH" music-manager refresh --config "$refresh_config" > loader.out 2>&1 \
                  && grep -q '^ERROR code=config_error' loader.out; then
                  echo "FAIL: packaged CLI rejected generated refresh config"
                  cat loader.out
                  exit 1
                fi

                usb_config=$(echo '${usbPush.serviceConfig.ExecStart}' | sed 's/.*"--config" "\([^"]*\)".*/\1/')
                for command in build "push --root /stick"; do
                  if music-manager usb $command --config "$usb_config" > loader.out 2>&1; then
                    echo "FAIL: CLI unexpectedly completed USB $command fixture"
                    exit 1
                  fi
                  case "$(< loader.out)" in
                    *'ERROR code=config_error'*)
                      echo "FAIL: packaged CLI rejected generated USB config for $command"
                      cat loader.out
                      exit 1
                      ;;
                  esac
                done

                for config_file in \
                  $(echo '${builtins.elemAt ingest.serviceConfig.ExecStart 1}' | sed 's/.*"--config" "\([^"]*\)".*/\1/') \
                  $(echo '${builtins.elemAt itunes.serviceConfig.ExecStart 1}' | sed 's/.*"--config" "\([^"]*\)".*/\1/') \
                  $(echo '${builtins.elemAt rekordbox.serviceConfig.ExecStart 1}' | sed 's/.*"--config" "\([^"]*\)".*/\1/') \
                  $(echo '${builtins.elemAt engine.serviceConfig.ExecStart 1}' | sed 's/.*"--config" "\([^"]*\)".*/\1/'); do
                  action=export
                  format=engine
                  case "$config_file" in
                    *ingest*) action=import; format=m3u ;;
                    *itunes*) format=itunes ;;
                    *rekordbox*) format=rekordbox ;;
                  esac
                  if music-manager "$action" --format "$format" --config "$config_file" > loader.out 2>&1; then
                    echo "FAIL: CLI unexpectedly completed fixture job"
                    exit 1
                  fi
                  case "$(< loader.out)" in
                    *'ERROR code=config_error'*)
                      echo "FAIL: packaged CLI rejected generated $format config"
                      exit 1
                      ;;
                  esac
                done

                touch "$out"
              '';
          };

          packages = {
            default = music-manager;
            music-manager = music-manager;
            engine-analysis-guest = pkgs.runCommand "engine-analysis-guest" { } ''
              install -D ${./windows/engine-analysis.ps1} $out/engine-analysis.ps1
            '';
            traktor-nml-utils = traktor-nml-utils;
            inherit pioneer-usb;
          };

          apps.default = {
            type = "app";
            program = pkgs.lib.getExe music-manager;
          };

          devShells.default = pkgs.mkShell {
            packages = with pkgs; [
              git
              just
              lefthook
              python314
              pyright
              ruff
              treefmt
              uv
            ];

            env = {
              # UV_PYTHON = "${pkgs.python314}/bin/python3.14";
              # USB delivery tests talk SFTP to a real OpenSSH server over a socket pair.
              SFTP_SERVER = "${pkgs.openssh}/libexec/sftp-server";
            };

            shellHook = ''
              unset PYTHONPATH
            '';
          };
        };
    };
}
