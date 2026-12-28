{
  description = "Tag and add music from the command line";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
      python = pkgs: pkgs.python3.withPackages (p: [ p.mutagen p.questionary ]);
    in
    {
      packages = forAll (pkgs: {
        default = pkgs.stdenvNoCC.mkDerivation {
          name = "a2k-music-tagger";
          src = pkgs.lib.fileset.toSource {
            root = ./.;
            fileset = pkgs.lib.fileset.fileFilter (f: f.hasExt "py") ./.;
          };
          nativeBuildInputs = [ pkgs.makeWrapper ];
          nativeCheckInputs = [ (python pkgs) pkgs.ffmpeg-headless pkgs.opustags ];
          doCheck = true;
          checkPhase = "HOME=$TMPDIR python3 -m unittest";
          # Tools already on PATH win, so a newer yt-dlp is not hidden.
          installPhase = ''
            install -Dt $out/share/a2k-music-tagger a2kmt.py music_paths.py tag_music.py ytm_add.py
            makeWrapper ${python pkgs}/bin/python3 $out/bin/a2kmt \
              --add-flags $out/share/a2k-music-tagger/a2kmt.py \
              --suffix PATH : ${pkgs.lib.makeBinPath [ pkgs.yt-dlp pkgs.ffmpeg-headless pkgs.opustags ]}
            makeWrapper ${python pkgs}/bin/python3 $out/bin/tag-music \
              --add-flags $out/share/a2k-music-tagger/tag_music.py \
              --suffix PATH : ${pkgs.lib.makeBinPath [ pkgs.ffmpeg-headless ]}
            makeWrapper ${python pkgs}/bin/python3 $out/bin/ytm-add \
              --add-flags $out/share/a2k-music-tagger/ytm_add.py \
              --suffix PATH : ${pkgs.lib.makeBinPath [ pkgs.yt-dlp pkgs.ffmpeg-headless pkgs.opustags ]}
          '';
          meta.mainProgram = "a2kmt";
          meta.license = pkgs.lib.licenses.gpl3Only;
        };
      });

      apps = forAll (pkgs:
        let app = name: {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/${name}";
        };
        in { default = app "a2kmt"; a2kmt = app "a2kmt"; tag-music = app "tag-music"; ytm-add = app "ytm-add"; });

      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = [ (python pkgs) pkgs.ffmpeg-headless pkgs.yt-dlp pkgs.opustags ];
        };
      });
    };
}
