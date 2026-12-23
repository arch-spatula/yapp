# Claude Code, Codex가 설치된 개발 셸에 진입
shell:
    nix develop

# 브라우저에서 봇들과 플레이합니다. 예: just play apl-seed-reentry --players 27
# 기본(pub-guide-freezeout)은 상대 성향을 무작위로 뽑습니다. 상대 구성이 정해진 게임:
#   just play leak-practice   누수 연습: 펍 5테이블 MTT(레귤러 45명, 500BB 스타트, 콜 대신 레이즈·폴드, 체크레이즈, 얇은 밸류, 푸시폴드,
#                             MDF 과폴드·턴 배럴·숏스택 오픈 후 폴드·SB 콜에 대한 스퀴즈)
#   just play home-game       처음 치는 사람이 대부분인 홈게임(8인, 100BB, 느린 블라인드)
play structure="pub-guide-freezeout" *args:
    nix develop --command python -m simulations.web simulations/structures/{{structure}}.toml {{args}}

# 저장된 최근 기록으로 누수 조정(퀴즈 비중·상대 구성)을 제안하고 y면 반영합니다. 게임 끝 화면·터미널에서 놓쳤을 때. 예: just tune leak-practice
tune structure="leak-practice":
    nix develop --command python -m analysis.tuning simulations/structures/{{structure}}.toml

# 쌓인 기록에서 누수 후보를 분석합니다. 예: just stats records/pub-guide-freezeout-0.phhs --player 나
stats *args:
    nix develop --command python -m analysis.leaks {{args}}

# 액션 트리(프리플랍~리버)에서 차례인 자리의 레인지·추천(상대 읽음·스택·보드 반영)을 브라우저에서 봅니다.
# 같은 서버의 /quiz 에서는 무작위 스팟 문제를 풉니다.
ranges *args:
    nix develop --command python -m bots.ranges {{args}}
