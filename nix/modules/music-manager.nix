# NixOS module for named music-manager state domains and action jobs.
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:

let
  cfg = config.services.music-manager;
  toml = pkgs.formats.toml { };
  nonNull = lib.filterAttrs (_: value: value != null);

  importFormats = [
    "nml"
    "m3u"
  ];
  libraryXmlFormats = {
    itunes = "iTunes";
    rekordbox = "rekordbox";
  };
  exportFormats = importFormats ++ builtins.attrNames libraryXmlFormats ++ [ "engine" ];

  libraryXmlOptions = outputExample: {
    output_file = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = outputExample;
    };
    location_base = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "file://localhost/M:/Music";
    };
    check_base_path = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/srv/music";
    };
  };

  stateModule = lib.types.submodule {
    options.path = lib.mkOption {
      type = lib.types.str;
      example = "/var/lib/playlist-sync/library.db";
      description = "Explicit absolute writable SQLite store path for this state domain.";
    };
  };

  jobModule = lib.types.submodule {
    options = {
      action = lib.mkOption {
        type = lib.types.enum [
          "import"
          "export"
        ];
        description = "Single CLI action performed by this job.";
      };

      state = lib.mkOption {
        type = lib.types.str;
        description = "Name of the state domain used by this job.";
      };

      format = lib.mkOption {
        type = lib.types.enum exportFormats;
        description = "Import source or export target format.";
      };

      configFile = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "/etc/playlist-sync/config.toml";
        description = "External TOML file used instead of generated job settings.";
      };

      extraArgs = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        example = [ "--fail-on-warning" ];
        description = "Arguments appended after the explicit format and config arguments.";
      };

      reportFile = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "/var/lib/playlist-sync/report.json";
        description = "Write a JSON run report to this path after the job.";
      };

      onSuccess = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Configured jobs started after this job succeeds.";
      };

      onFailure = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Configured jobs started after this job fails.";
      };

      nml = {
        library_root = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "M:\\Music";
        };
        collection_path = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/data/traktor/collection.nml";
        };
        sandbox_name = lib.mkOption {
          type = lib.types.str;
          default = "Imported Playlists";
        };
      };

      m3u = {
        library_root = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/data/music";
        };
        output_dir = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/data/playlists/exported";
        };
        import_dir = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/data/playlists/to-import";
        };
      };

      itunes = libraryXmlOptions "/data/playlists/iTunes Music Library.xml";
      rekordbox = libraryXmlOptions "/data/playlists/rekordbox.xml";

      engine = {
        database_path = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/mnt/engine/Engine Library/Database2/m.db";
        };
        track_path_prefix = lib.mkOption {
          type = lib.types.str;
          default = "..";
        };
        managed_root = lib.mkOption {
          type = lib.types.str;
          default = "Playlist Sync";
        };
        check_base_path = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "/srv/music";
          description = "Worker-side library mount for missing-file warnings and for inserting tracks Engine does not know yet.";
        };
      };
    };
  };

  usbModule = lib.types.submodule {
    options = {
      library = lib.mkOption {
        type = lib.types.str;
        example = "/srv/music/Engine Library";
        description = "Engine Library directory exported to the stick; read only while Engine is closed.";
      };
      output_dir = lib.mkOption {
        type = lib.types.str;
        example = "/var/lib/playlist-sync/usb";
        description = "Writable directory holding each format's USB generations and manifests.";
      };
      state_dir = lib.mkOption {
        type = lib.types.str;
        example = "/var/lib/playlist-sync/usb-state";
        description = "Writable directory for per-stick delivery records, database copies and the delivery lock, shared by every transport.";
      };
      playlist_root = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "Playlist Sync";
        description = "Top-level Engine playlist exported with its descendants; null exports every playlist.";
      };
      formats = lib.mkOption {
        type = lib.types.nonEmptyListOf (
          lib.types.enum [
            "engine"
            "pioneer"
          ]
        );
        default = [
          "engine"
          "pioneer"
        ];
        description = "USB libraries built and delivered to the stick.";
      };

      device = lib.mkOption {
        default = null;
        description = "SFTP target for delivery; null builds without a push unit.";
        type = lib.types.nullOr (
          lib.types.submodule {
            options = {
              host = lib.mkOption {
                type = lib.types.str;
                example = "192.168.0.203";
              };
              port = lib.mkOption {
                type = lib.types.port;
                default = 22;
              };
              user = lib.mkOption {
                type = lib.types.str;
                example = "me";
              };
              key_file = lib.mkOption {
                type = lib.types.str;
                example = "/var/lib/playlist-sync/.ssh/dj-usb";
                description = "Private SSH key readable by the service user.";
              };
              known_hosts = lib.mkOption {
                type = lib.types.str;
                example = "/var/lib/playlist-sync/.ssh/dj-usb-known-hosts";
                description = "known_hosts file pinning the device's host key.";
              };
            };
          }
        );
      };
    };
  };

  refreshModule = lib.types.submodule {
    options = {
      units = lib.mkOption {
        type = lib.types.nonEmptyListOf lib.types.str;
        example = [
          "music-manager-import@navidrome.service"
          "music-manager-usb-build@dj.service"
        ];
        description = "Units started in order; a failed unit skips the rest.";
      };
      reports = lib.mkOption {
        type = lib.types.attrsOf lib.types.str;
        default = { };
        description = "JSON report written by a unit, attached to its step. USB build units are added automatically.";
      };
    };
  };
  refreshUnits = lib.unique (
    lib.concatMap (refresh: refresh.units) (builtins.attrValues cfg.refresh)
  );
  usbBuildReport = usb: "${usb.output_dir}/build-report.json";
  refreshService =
    name: refresh:
    let
      builds = lib.mapAttrs' (
        usbName: usb: lib.nameValuePair "music-manager-usb-build@${usbName}.service" (usbBuildReport usb)
      ) usbExports;
      settings = toml.generate "music-manager-refresh-${name}.toml" {
        runs.dir = cfg.runsDir;
        refresh = nonNull {
          inherit (refresh) units;
          reports = lib.filterAttrs (unit: _: lib.elem unit refresh.units) builds // refresh.reports;
        };
      };
    in
    lib.nameValuePair "music-manager-refresh-${name}" {
      description = "Playlist sync refresh ${name}";
      serviceConfig = commonServiceConfig // {
        ExecStart = utils.escapeSystemdExecArgs [
          (lib.getExe cfg.package)
          "refresh"
          "--config"
          (toString settings)
        ];
      };
    };

  usbExports = cfg.usb;
  usbConfig =
    name: usb:
    toml.generate "music-manager-usb-${name}.toml" {
      runs.dir = cfg.runsDir;
      usb = nonNull usb;
    };
  usbBuildService =
    name: usb:
    lib.nameValuePair "music-manager-usb-build@${name}" {
      description = "Playlist sync USB build ${name}";
      overrideStrategy = "asDropin";
      serviceConfig.ExecStart = [
        ""
        (utils.escapeSystemdExecArgs [
          (lib.getExe cfg.package)
          "usb"
          "build"
          "--config"
          (toString (usbConfig name usb))
          "--report-file"
          (usbBuildReport usb)
        ])
      ];
    };
  # Instanced by the stick root: music-manager-usb-push-<name>@$(systemd-escape --path <root>).
  usbPushService =
    name: usb:
    lib.nameValuePair "music-manager-usb-push-${name}@" {
      description = "Playlist sync USB push ${name} to %I";
      serviceConfig = commonServiceConfig // {
        ExecStart = "${
          utils.escapeSystemdExecArgs [
            (lib.getExe cfg.package)
            "usb"
            "push"
            "--config"
            (toString (usbConfig name usb))
            "--apply"
            "--root"
          ]
        } %I";
      };
    };
  usbPushExports = lib.filterAttrs (_: usb: usb.device != null) usbExports;

  jobs = cfg.jobs;
  jobNames = builtins.attrNames jobs;
  selectedFormatSettings =
    job:
    {
      nml = [
        job.nml.library_root
        job.nml.collection_path
        (if job.nml.sandbox_name == "Imported Playlists" then null else job.nml.sandbox_name)
      ];
      m3u = [
        job.m3u.library_root
        job.m3u.output_dir
        job.m3u.import_dir
      ];
      engine = [
        job.engine.database_path
        (if job.engine.track_path_prefix == ".." then null else job.engine.track_path_prefix)
        (if job.engine.managed_root == "Playlist Sync" then null else job.engine.managed_root)
        job.engine.check_base_path
      ];
    }
    // lib.mapAttrs (format: _: [
      job.${format}.output_file
      job.${format}.location_base
      job.${format}.check_base_path
    ]) libraryXmlFormats;

  validFileUriAuthority =
    authority:
    authority == ""
    || authority == "localhost"
    || (
      builtins.match "^[A-Za-z0-9._~!$&'()*+,;=%-]+$" authority != null
      && builtins.match "^-.*|.*-$" authority == null
    );

  validFileUri =
    uri:
    let
      remainder = lib.removePrefix "file://" uri;
      parts = lib.splitString "/" remainder;
      authority = builtins.head parts;
    in
    lib.hasPrefix "file://" uri
    && builtins.length parts > 1
    && builtins.match "[!-~]*" uri != null
    && builtins.match "^[^%]*(%[0-9A-Fa-f]{2}[^%]*)*$" uri != null
    && builtins.match "^[^?#]*$" uri != null
    && validFileUriAuthority authority;

  jobUnitName = name: "music-manager-${jobs.${name}.action}@${name}.service";

  generatedConfig =
    name: job:
    toml.generate "music-manager-${name}.toml" (
      {
        store.path = cfg.states.${job.state}.path or "/invalid-missing-state";
      }
      // lib.setAttrByPath [ job.format ] (nonNull job.${job.format})
    );

  effectiveConfig =
    name: job: if job.configFile != null then job.configFile else generatedConfig name job;

  jobExec =
    name: job:
    utils.escapeSystemdExecArgs (
      [
        (lib.getExe cfg.package)
        job.action
        "--format"
        job.format
        "--config"
        (toString (effectiveConfig name job))
      ]
      ++ lib.optionals (job.reportFile != null) [
        "--report-file"
        job.reportFile
      ]
      ++ job.extraArgs
    );

  commonServiceConfig = {
    Type = "oneshot";
    Restart = "no";
  }
  // lib.optionalAttrs (cfg.user != null) {
    User = cfg.user;
    Group = cfg.group;
  }
  // lib.optionalAttrs (cfg.user != null && cfg.supplementaryGroups != [ ]) {
    SupplementaryGroups = cfg.supplementaryGroups;
  };

  templateService = action: {
    description = "Playlist sync ${action} job %i";
    wantedBy = [ ];
    after = [ ];
    serviceConfig = commonServiceConfig // {
      ExecStart = "${lib.getExe cfg.package} ${action}";
    };
  };

  instanceService =
    name: job:
    lib.nameValuePair "music-manager-${job.action}@${name}" {
      description = "Playlist sync ${job.action} job ${name}";
      overrideStrategy = "asDropin";
      unitConfig.OnSuccess = map jobUnitName job.onSuccess;
      unitConfig.OnFailure = map jobUnitName job.onFailure;
      serviceConfig.ExecStart = [
        ""
        (jobExec name job)
      ];
    };

  importsForState =
    stateName:
    lib.filter (name: jobs.${name}.action == "import" && jobs.${name}.state == stateName) jobNames;

  fanOutKinds = [
    "onSuccess"
    "onFailure"
  ];

  fanOutTargets = kind: name: jobs.${name}.${kind};

  hasCycleFrom =
    kind: path: name:
    lib.elem name path
    || (
      builtins.hasAttr name jobs
      && lib.any (hasCycleFrom kind (path ++ [ name ])) (fanOutTargets kind name)
    );

  stateAssertions = lib.mapAttrsToList (name: state: {
    assertion = lib.hasPrefix "/" state.path;
    message = "services.music-manager.states.${name}.path must be an absolute runtime path.";
  }) cfg.states;

  jobAssertions = lib.concatMap (
    name:
    let
      job = jobs.${name};
      prefix = "services.music-manager.jobs.${name}";
      generated = job.configFile == null;
    in
    [
      {
        assertion = builtins.match "^[A-Za-z0-9][A-Za-z0-9_-]*$" name != null;
        message = "${prefix}: job names must match ^[A-Za-z0-9][A-Za-z0-9_-]*$.";
      }
      {
        assertion = builtins.hasAttr job.state cfg.states;
        message = "${prefix}.state references missing state '${job.state}'.";
      }
      {
        assertion = job.action == "export" || lib.elem job.format importFormats;
        message = "${prefix}.format '${job.format}' is not supported for import jobs.";
      }
    ]
    ++ lib.concatMap (
      kind:
      let
        targets = job.${kind};
      in
      [
        {
          assertion = lib.all (target: builtins.hasAttr target jobs) targets;
          message = "${prefix}.${kind} references a missing job.";
        }
        {
          assertion = !(lib.elem name targets);
          message = "${prefix}.${kind} must not reference itself.";
        }
        {
          assertion = !(hasCycleFrom kind [ ] name);
          message = "${prefix}.${kind} reaches a cycle.";
        }
      ]
    ) fanOutKinds
    ++ [
      {
        assertion =
          job.configFile == null || lib.all (value: value == null) (selectedFormatSettings job).${job.format};
        message = "${prefix}.configFile cannot be combined with selected-format generated settings.";
      }
    ]
    ++ lib.optionals (generated && job.format == "nml") [
      {
        assertion = job.nml.library_root != null;
        message = "${prefix}.nml.library_root is required for generated NML config.";
      }
      {
        assertion = job.nml.collection_path != null;
        message = "${prefix}.nml.collection_path is required for generated NML config.";
      }
    ]
    ++ lib.optionals (generated && job.action == "import" && job.format == "m3u") [
      {
        assertion = job.m3u.library_root != null;
        message = "${prefix}.m3u.library_root is required for generated M3U import config.";
      }
      {
        assertion = job.m3u.import_dir != null;
        message = "${prefix}.m3u.import_dir is required for generated M3U import config.";
      }
    ]
    ++ lib.optionals (generated && job.action == "export" && job.format == "m3u") [
      {
        assertion = job.m3u.library_root != null;
        message = "${prefix}.m3u.library_root is required for generated M3U export config.";
      }
      {
        assertion = job.m3u.output_dir != null;
        message = "${prefix}.m3u.output_dir is required for generated M3U export config.";
      }
    ]
    ++ lib.optionals (generated && libraryXmlFormats ? ${job.format}) [
      {
        assertion = job.${job.format}.output_file != null;
        message = "${prefix}.${job.format}.output_file is required for generated ${
          libraryXmlFormats.${job.format}
        } config.";
      }
      {
        assertion = job.${job.format}.location_base != null && validFileUri job.${job.format}.location_base;
        message = "${prefix}.${job.format}.location_base must be a complete absolute file: URI.";
      }
    ]
    ++ lib.optionals (generated && job.format == "engine") [
      {
        assertion = job.engine.database_path != null;
        message = "${prefix}.engine.database_path is required for generated Engine config.";
      }
    ]
  ) jobNames;
in
{
  options.services.music-manager = {
    enable = lib.mkEnableOption "named music-manager jobs";
    package = lib.mkPackageOption pkgs "music-manager" { };

    user = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = "playlist-sync";
      description = "Shared account for every generated job; null runs jobs as root.";
    };

    group = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = "playlist-sync";
      description = "Shared primary group; null is valid only when user is null.";
    };

    supplementaryGroups = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Existing groups added to every generated job.";
    };

    runsDir = lib.mkOption {
      type = lib.types.str;
      default = "/var/lib/playlist-sync/runs";
      example = "/var/lib/playlist-sync/runs";
      description = "Directory where refresh and USB actions record their runs (request, event log and final report), one subdirectory per run.";
    };

    states = lib.mkOption {
      type = lib.types.attrsOf stateModule;
      default = { };
      description = "Named isolated playlist-state domains.";
    };

    jobs = lib.mkOption {
      type = lib.types.attrsOf jobModule;
      default = { };
      description = "Named independently triggerable import and export jobs.";
    };

    usb = lib.mkOption {
      type = lib.types.attrsOf usbModule;
      default = { };
      description = "Named USB exports: a build unit and, with a device, a push template instanced by the stick root.";
    };

    refresh = lib.mkOption {
      type = lib.types.attrsOf refreshModule;
      default = { };
      description = "Named refresh workflows: one unit that starts other units in order and reports one outcome.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.user == null || cfg.group != null;
        message = "services.music-manager.group is required when user is non-null.";
      }
      {
        assertion = cfg.user != null || cfg.group == null;
        message = "services.music-manager.group must be null when user is null.";
      }
      {
        assertion = cfg.user == null || cfg.user == cfg.group;
        message = "services.music-manager.user and group must use the same identity name.";
      }
      {
        assertion =
          lib.length (lib.unique (map (state: state.path) (builtins.attrValues cfg.states)))
          == lib.length (builtins.attrValues cfg.states);
        message = "services.music-manager.states must use distinct store paths.";
      }
      {
        assertion = lib.all (stateName: lib.length (importsForState stateName) <= 1) (
          builtins.attrNames cfg.states
        );
        message = "services.music-manager.states allow at most one import job per state.";
      }
    ]
    ++ stateAssertions
    ++ jobAssertions
    ++ [
      {
        assertion = cfg.refresh == { } || cfg.user != null;
        message = "services.music-manager.refresh needs a non-root user for its polkit rule.";
      }
    ];

    users.groups = lib.optionalAttrs (cfg.user == "playlist-sync" && cfg.group == "playlist-sync") {
      playlist-sync = { };
    };
    users.users = lib.optionalAttrs (cfg.user == "playlist-sync" && cfg.group == "playlist-sync") {
      playlist-sync = {
        isSystemUser = true;
        group = "playlist-sync";
      };
    };

    systemd.services =
      lib.optionalAttrs (lib.any (name: jobs.${name}.action == "import") jobNames) {
        "music-manager-import@" = templateService "import";
      }
      // lib.optionalAttrs (lib.any (name: jobs.${name}.action == "export") jobNames) {
        "music-manager-export@" = templateService "export";
      }
      // lib.optionalAttrs (usbExports != { }) {
        "music-manager-usb-build@" = templateService "usb build";
      }
      // builtins.listToAttrs (lib.mapAttrsToList instanceService jobs)
      // builtins.listToAttrs (lib.mapAttrsToList usbBuildService usbExports)
      // builtins.listToAttrs (lib.mapAttrsToList usbPushService usbPushExports)
      // builtins.listToAttrs (lib.mapAttrsToList refreshService cfg.refresh);

    security.polkit = lib.mkIf (cfg.refresh != { } && cfg.user != null) {
      enable = true;
      extraConfig = ''
        polkit.addRule(function(action, subject) {
          var units = ${builtins.toJSON refreshUnits};
          if (action.id == "org.freedesktop.systemd1.manage-units"
              && subject.user == ${builtins.toJSON cfg.user}
              && action.lookup("verb") == "start"
              && units.indexOf(action.lookup("unit")) >= 0) {
            return polkit.Result.YES;
          }
        });
      '';
    };
  };
}
