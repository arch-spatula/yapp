# Claude Code, Codex가 설치된 개발 셸에 진입
shell:
    nix develop

# 브라우저에서 봇들과 플레이합니다. 예: just play apl-seed-reentry --players 27
play structure="pub-guide-freezeout" *args:
    nix develop --command python -m simulations.web simulations/structures/{{structure}}.toml {{args}}

# 쌓인 기록에서 누수 후보를 분석합니다. 예: just stats records/pub-guide-freezeout-0.phhs --player 나
stats *args:
    nix develop --command python -m analysis.leaks {{args}}

# 성향별 프리플랍 레인지를 13×13 표로 봅니다. 예: just ranges 피쉬
ranges *args:
    nix develop --command python -m bots.ranges {{args}}
