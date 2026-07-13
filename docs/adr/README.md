# Architecture Decision Records

이 디렉터리는 프로젝트의 주요 기술 결정을 ADR(Architecture Decision Record)로 기록한다.

## 파일명 규칙

ADR 파일명은 다음 형식을 사용한다.

```text
YYYY-MM-DD-<decision-slug>.md
```

- `YYYY-MM-DD`는 결정을 기록한 날짜다.
- `decision-slug`는 결정 내용을 요약하는 소문자 영문 kebab-case 표현이다.
- 같은 날짜에 여러 결정을 기록하면 각각 다른 `decision-slug`를 사용한다.
- 한번 기록한 ADR의 날짜와 파일명은 문서 링크의 안정성을 위해 원칙적으로 변경하지 않는다.

예:

```text
2026-07-04-use-python-and-quarto-for-analysis-notes.md
```

## 문서 구성

각 ADR에는 최소한 다음 내용을 기록한다.

- 제목
- 상태
- 날짜
- 배경
- 결정
- 근거
- 영향

결정하지 않은 사항이 있다면 명시적으로 구분해 후속 결정의 범위를 남긴다.

## 상태

상태는 필요에 따라 `제안`, `채택`, `폐기`, `대체됨` 중 하나를 사용한다.
기존 결정을 변경할 때는 원본을 삭제하거나 덮어쓰지 않고 새 ADR을 추가하며, 서로의 관계를 문서에 기록한다.
