# crontab-monitor

Hermes Webapp(및 Hermes Desktop)에서 이 서버에 **어떤 crontab 작업이 주기적으로 실행되는지** 보여주는 Hermes 플러그인입니다.

- `crontab -l` 목록 (선택: `/etc/crontab`, `/etc/cron.d/*`, `/etc/cron.{hourly,daily,...}`)
- 각 작업 옆에 **스케줄 설명**(`30 9 * * 1-5` → "평일(월~금) 09:30")과 **명령 설명**(`cd /srv && python3 x.py >> a.log 2>&1` → "Python 스크립트 실행: x.py (출력을 a.log 에 추가 기록, 에러도 같은 곳에 기록)")을 붙여 줍니다
- 다음 실행 시각, 주석 처리된(비활성) 작업, 경고(lint), 검색, 크론식 해석기
- 에이전트 도구 `crontab_list` / `crontab_explain`, 슬래시 명령 `/crontab`

**읽기 전용**입니다. 크론탭을 수정하지 않습니다.

## 구조

```
crontab-monitor/
├── plugin.yaml              # 에이전트 쪽 매니페스트 (도구, 슬래시 명령)
├── __init__.py              # register(ctx): crontab_list, crontab_explain, /crontab
├── crontab_core.py          # 파서/설명기/다음 실행 계산 (표준 라이브러리만 사용)
├── dashboard/
│   ├── manifest.json        # { "name": "crontab-monitor", "api": "plugin_api.py" }
│   └── plugin_api.py        # GET /jobs, POST /explain → /api/plugins/crontab-monitor/*
├── desktop/
│   └── plugin.js            # Webapp/Desktop UI: /crontab 페이지, 사이드바, ⌘K, 상태바
└── tests/
```

## 설치

Hermes가 돌아가는 머신에서:

```bash
# 방법 1) GitHub에서 설치
hermes plugins install <owner>/crontab-monitor --enable

# 방법 2) 개발용: 체크아웃을 링크
git clone https://github.com/<owner>/crontab-monitor ~/src/crontab-monitor
ln -s ~/src/crontab-monitor ~/.hermes/plugins/crontab-monitor
hermes plugins enable crontab-monitor
```

그다음:

1. **게이트웨이 재시작** (백엔드 라우트는 시작할 때 마운트됨): `hermes webapp` 이 필요하면 재시작해 줍니다
2. Webapp에서 **Capabilities → Plugins**(새 UI는 Hermes Market → Plugins)에서 `crontab-monitor` 를 켭니다. Desktop 쪽 플러그인은 기본으로 꺼져 있습니다
3. 사이드바의 **Crontab** 또는 ⌘K → "Open Crontab Monitor"

점검: `hermes plugins doctor crontab-monitor`

> `crontab -l` 은 **Hermes 게이트웨이를 실행 중인 OS 사용자** 기준으로 실행됩니다.

## 사용

| 위치 | 사용법 |
|---|---|
| Webapp / Desktop | `/crontab` 페이지: 출처 전환(crontab -l / /etc/cron* / 전체), 검색, 비활성 표시, 자세히(단계·다음 5회), 해석기 |
| 채팅 | `/crontab`, `/crontab all`, `/crontab */5 * * * *` |
| 에이전트 | "이 서버에 돌고 있는 크론 뭐 있어?" → `crontab_list` 도구 |
| REST | `GET /api/plugins/crontab-monitor/jobs?source=user\|system\|all&next=5`, `POST /api/plugins/crontab-monitor/explain {"line": "..."}` |

## 감지하는 경고

- 이스케이프하지 않은 `%` (cron은 줄바꿈으로 바꿈. `date +%F` → `date +\%F`)
- 출력 리다이렉트 없음 (메일로 가거나 버려짐)
- 매분 실행
- 일(day)과 요일(weekday)을 둘 다 지정함 → OR로 동작
- PATH 없이 상대 경로 명령
- crontab 안의 `sudo`

## 로드맵 (추가하면 좋을 기능)

1. **실행 이력/성공 여부**: `journalctl -u cron` / `/var/log/syslog` 에서 `CRON[pid]: (user) CMD (...)` 줄을 읽어 작업별 마지막 실행 시각 표시
2. **실패 알림**: 로그 파일에서 에러를 찾거나 종료 코드를 기록하는 래퍼(`cronwrap`)를 두고, 실패하면 Hermes 메시징(Slack/Telegram)으로 알림
3. **놓친 실행 감지**: 예정 시각이 지났는데 실행 로그가 없으면 경고 (서버가 꺼져 있었거나 cron 데몬이 멈춘 경우)
4. **타임라인/히트맵**: 24시간 × 7일 그리드에 실행을 표시해 같은 시각에 몰린 작업 찾기
5. **로그 꼬리 보기**: `>> /var/log/x.log` 로 리다이렉트된 파일의 마지막 N줄 보기
6. **변경 감지**: 크론탭 해시를 저장해 두고 바뀌면 diff 와 함께 알림 (`broadcast_plugin_event` 로 UI 갱신)
7. **편집/켜기·끄기/지금 실행** (쓰기 기능): 승인 절차를 거쳐 줄을 주석 처리/해제하거나 한 번 실행. 보안상 별도 설정으로만 켜기
8. **systemd timer 같이 보기**: `systemctl list-timers` 결과를 같은 화면에
9. **여러 사용자**: root 권한이 있을 때 `crontab -l -u <user>` 로 모든 사용자 보기
10. **자연어로 크론 만들기**: "평일 아침 9시 반에 리포트" → `30 9 * * 1-5` (에이전트 도구)

## 개발

```bash
python3 -m pytest -q -p no:cacheprovider tests
```

## 라이선스

MIT
