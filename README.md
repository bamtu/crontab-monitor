# crontab-monitor

Hermes Webapp에서 crontab에 등록된 작업 목록을 보여주는 Hermes 플러그인입니다.

## 기능

- `crontab -l` 작업 목록 표시
- 작업마다 실행 시각 설명 (예: `30 9 * * 1-5` → 평일(월~금) 09:30)
- 작업마다 명령 설명
- 다음 실행 시각, 주석 처리된 작업 표시, 설정 실수 경고

## 동작 범위

- 읽기 전용입니다. crontab을 수정하거나 작업을 실행하지 않습니다.
- 외부 네트워크 요청을 하지 않습니다.
- Python 표준 라이브러리만 사용합니다.

## 구성

| 파일 | 역할 |
|---|---|
| `plugin.yaml`, `__init__.py` | 플러그인 정보, 에이전트 도구 등록 |
| `crontab_core.py` | crontab 파싱과 설명 생성 |
| `dashboard/` | Webapp이 호출하는 조회 API |
| `desktop/plugin.js` | Webapp 화면 |
| `tests/` | 테스트 |

## 라이선스

MIT
