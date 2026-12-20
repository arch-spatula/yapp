# Claude Code, Codex가 설치된 개발 셸에 진입
shell:
    nix develop

# 브라우저에서 봇들과 플레이합니다. 예: just play apl-seed-reentry --players 27
play structure="pub-guide-freezeout" *args:
    nix develop --command python -m simulations.web simulations/structures/{{structure}}.toml {{args}}

# 쌓인 기록에서 누수 후보를 분석합니다. 예: just stats records/pub-guide-freezeout-0.phhs --player 나
stats *args:
    nix develop --command python -m analysis.leaks {{args}}

# 액션 트리(프리플랍~리버)에서 차례인 자리의 레인지·추천(상대 읽음·스택·보드 반영)을 브라우저에서 봅니다.
# 같은 서버의 /quiz 에서는 무작위 스팟 문제를 풉니다.
ranges *args:
    nix develop --command python -m bots.ranges {{args}}
