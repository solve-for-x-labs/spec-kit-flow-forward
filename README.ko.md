<p align="center">
  <img src="docs/assets/hero.svg" alt="Spec Flow-Forward — 공식 Spec Kit 커뮤니티 확장" width="100%">
</p>

<h1 align="center">Spec Flow-Forward (한국어 가이드)</h1>

<p align="center">
  <strong>이미 끝난 기획서(스펙)를 실수로 덮어쓰지 않도록 잠그고, 기능 간 요구사항 연결 상태를 1장짜리 시각 HTML 보드로 한눈에 확인하세요.</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.ko.md"><strong>한국어</strong></a>
</p>

---

## 비개발자·PM·대표님을 위한 30초 설명

기능이 5개, 10개 쌓이다 보면 **"이전 기능의 요구사항이 새 기능에 제대로 이어졌는지"**, **"이미 배포된 옛날 스펙 문서를 누군가 실수로 고치지 않았는지"** 사람이 매번 확인하기 어렵습니다.

**Spec Flow-Forward**는 GitHub [Spec Kit](https://github.com/github/spec-kit) 공식 커뮤니티 카탈로그에 정식 등재된 확장으로, 복잡한 설정이나 외부 라이브러리 없이 두 가지를 자동으로 지켜줍니다:

1. **스펙 이어쓰기(Flow-Forward) 연결 검증**: 새 기능 스펙이 참조한 이전 요구사항(`FR-001` 등)이 실제로 존재하는지, 폐기(`RETIRED`)되지 않았는지 자동 검사
2. **완료 스펙 잠금(Immutability)**: 이미 완료·배포된 기능 폴더를 Git 트리 해시로 잠가 우발적 수정을 즉시 감지
3. **비개발자 공유용 단일 HTML 보드(`flow-forward-report.html`)**:
   - **🟢 통과 / 🟡 주의 / 🔴 차단** 신호등 배너
   - **기능 간 연결 지도(SVG 그래프)** — 깨진 연결은 빨간 점선으로 한눈에 표시
   - **한국어/영어 실시간 전환** + **PR·Slack 요약 1클릭 복사** + **PDF 인쇄**

---

## 30초 설치 및 시각 보드 생성

```bash
# 1. 공식 Spec Kit 카탈로그에서 설치
specify extension add flow-forward

# 2. 시각 추적성·잠금 보드 1줄 생성 (브라우저에서 바로 열기)
python3 .specify/extensions/flow-forward/scripts/python/flow_forward.py report --out flow-forward-report.html
open flow-forward-report.html
```

코딩 에이전트 안에서는 아래 3개 슬래시 명령으로 바로 실행할 수 있습니다:
- **`/speckit.flow-forward.report`**: 비개발자 공유용 시각 HTML 보드(`flow-forward-report.html`) 생성
- **`/speckit.flow-forward.check`**: 기능 간 요구사항 링크 및 잠금 폴더 무결성 검사
- **`/speckit.flow-forward.lock`**: 완료된 기능 폴더를 잠금 파일(`.specify/flow-forward-locks.json`)에 등록

---

## 스펙 작성 예시

후속 기능의 `spec.md`에 `## Related requirements` 섹션만 적으면 자동으로 추적 지도에 연결됩니다:

```markdown
## Related requirements

- [FR-001](../001-backup-retry/spec.md): 1회 재시도 실패 이후에만 운영자 알림 발송
- 001-backup-retry NFR-001
```

## 안전 원칙

- **완전 선택형(Opt-in)**: 설치한 프로젝트에서만 동작하며 Spec Kit 기본 흐름을 전혀 변경하지 않습니다.
- **읽기 전용 기본**: `check`, `report`, `graph`, `verify-immutable`은 기존 스펙·코드 파일을 단 한 줄도 수정하지 않습니다.
- **제로 의존성**: Python 3.9+ 표준 라이브러리만으로 동작해 macOS · Linux · Windows PowerShell 어디서나 동일하게 실행됩니다.

자세한 CI 게이트(`jq`) 및 설정 옵션은 영문 [README.md](README.md)를 참고하세요.
