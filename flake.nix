{
  description = "yapp dev shell";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs {
        inherit system;
        config.allowUnfreePredicate = pkg: nixpkgs.lib.getName pkg == "claude-code";
      };

      # openai/codex GitHub 릴리스의 공식 정적(musl) 바이너리로 버전을 고정한다.
      codex = pkgs.stdenvNoCC.mkDerivation rec {
        pname = "codex";
        version = "0.179.0";
        src = pkgs.fetchurl {
          url = "https://github.com/openai/codex/releases/download/rust-v${version}/codex-x86_64-unknown-linux-musl.tar.gz";
          hash = "sha256:8b465d21c85547983e2b4c789f5c05075b746fcff7cd67455b65481c78c93e74";
        };
        sourceRoot = ".";
        installPhase = ''
          install -Dm755 codex-x86_64-unknown-linux-musl $out/bin/codex
        '';
      };

      # PyPI 공식 배포본으로 버전을 고정한다(nixpkgs에 없음, 의존성 없음).
      pokerkit = pkgs.python3Packages.buildPythonPackage rec {
        pname = "pokerkit";
        version = "0.7.8";
        pyproject = true;
        src = pkgs.python3Packages.fetchPypi {
          inherit pname version;
          hash = "sha256:1efa02cdf67d2c7c0d89bf7931ef8a8884e3cd4c5ec90d9c5657a47fd72f3659";
        };
        build-system = [ pkgs.python3Packages.setuptools ];
      };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = [
          codex
          # 공식 배포처(downloads.claude.ai)의 manifest.zst.json 값으로 버전을 고정한다.
          (pkgs.claude-code.override {
            manifest = {
              version = "2.1.353";
              platforms.linux-x64 = {
                binary = "claude.zst";
                checksum = "95c3acaccb362875218c36a2bb9f8f3019a7b92298f9bedbbcfc1bc4fa561bb2";
              };
            };
          })
          (pkgs.python3.withPackages (ps: [ pokerkit ]))
        ];
      };
    };
}
