{
  lib,
  rustPlatform,
  openssl,
  pkg-config,
  sqlcipher,
}:
rustPlatform.buildRustPackage {
  pname = "pioneer-usb";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [
      ../../pioneer-usb/Cargo.toml
      ../../pioneer-usb/Cargo.lock
      ../../pioneer-usb/src
      # The snapshot contract fixture shared with the Python tests.
      ../../tests/fixtures/snapshot.json
    ];
  };
  buildAndTestSubdir = "pioneer-usb";
  cargoRoot = "pioneer-usb";
  cargoLock = {
    lockFile = ../../pioneer-usb/Cargo.lock;
    outputHashes."rbl-analysis-1.10.0" = "sha256-uwevTD94eLfaDRfE3Ithe486oDt5yXvm8NHhXi4QJGg=";
  };
  nativeBuildInputs = [ pkg-config ];
  buildInputs = [
    openssl
    sqlcipher
  ];
  env = {
    OPENSSL_NO_VENDOR = "1";
    LIBSQLITE3_SYS_USE_PKG_CONFIG = "1";
  };
  meta = {
    description = "Pioneer USB library writer for music-manager snapshots";
    license = lib.licenses.gpl3Plus;
    mainProgram = "pioneer-usb";
  };
}
