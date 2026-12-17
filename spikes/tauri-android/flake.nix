{
  description = "Tauri 2 Android/desktop capability spike";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    fenix = {
      url = "github:nix-community/fenix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      fenix,
    }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs {
        inherit system;
        config = {
          allowUnfree = true;
          android_sdk.accept_license = true;
        };
      };
      android = pkgs.androidenv.composeAndroidPackages {
        platformVersions = [
          "36"
          "37"
        ];
        buildToolsVersions = [
          "36.0.0"
          "37.0.0"
        ];
        abiVersions = [
          "arm64-v8a"
          "x86_64"
        ];
        includeNDK = true;
        includeEmulator = false;
        includeSystemImages = false;
        useGoogleAPIs = false;
      };
      rust = fenix.packages.${system}.combine [
        fenix.packages.${system}.stable.rustc
        fenix.packages.${system}.stable.cargo
        fenix.packages.${system}.targets."aarch64-linux-android".stable.rust-std
        fenix.packages.${system}.targets."x86_64-linux-android".stable.rust-std
      ];
      sdk = android.androidsdk;
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = [
          rust
          pkgs.cargo-tauri
          sdk
          pkgs.jdk21
          pkgs.gradle
          pkgs.just
          pkgs.android-tools
          pkgs.python3
          pkgs.pkg-config
          pkgs.openssl
          pkgs.webkitgtk_4_1
          pkgs.gtk3
          pkgs.libsoup_3
          pkgs.glib
          pkgs.cairo
          pkgs.pango
          pkgs.gdk-pixbuf
          pkgs.librsvg
          pkgs.dbus
          pkgs.zlib
        ];
        ANDROID_HOME = "${sdk}/libexec/android-sdk";
        ANDROID_SDK_ROOT = "${sdk}/libexec/android-sdk";
        JAVA_HOME = "${pkgs.jdk21}";
        shellHook = ''
          export GRADLE_USER_HOME="''${GRADLE_USER_HOME:-$HOME/.cache/gradle}"
          export ANDROID_USER_HOME="''${ANDROID_USER_HOME:-$HOME/.cache/android}"
          export PATH="$ANDROID_HOME/platform-tools:$PATH"
          NDK_DIR="$(ls -d "$ANDROID_HOME"/ndk/* 2>/dev/null | head -1)"
          if [ -z "$NDK_DIR" ] && [ -d "$ANDROID_HOME/ndk-bundle" ]; then
            NDK_DIR="$ANDROID_HOME/ndk-bundle"
          fi
          export NDK_HOME="$NDK_DIR"
          export ANDROID_NDK_HOME="$NDK_DIR"
          if [ -n "$NDK_DIR" ]; then
            TOOLCHAIN="$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/bin"
            export AR_aarch64_linux_android="$TOOLCHAIN/llvm-ar"
            export CC_aarch64_linux_android="$TOOLCHAIN/aarch64-linux-android24-clang"
            export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$TOOLCHAIN/aarch64-linux-android24-clang"
            export AR_x86_64_linux_android="$TOOLCHAIN/llvm-ar"
            export CC_x86_64_linux_android="$TOOLCHAIN/x86_64-linux-android24-clang"
            export CARGO_TARGET_X86_64_LINUX_ANDROID_LINKER="$TOOLCHAIN/x86_64-linux-android24-clang"
          fi
          echo "Android SDK: $ANDROID_HOME"
          echo "Android NDK: $NDK_HOME"
          echo "Rust: $(rustc --version)"
        '';
      };
    };
}
