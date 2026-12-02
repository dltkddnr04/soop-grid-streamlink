# lymcall 시네티 A/V 시작 경계 진단

## 판정 요약

`media_track_coverage_incomplete`의 **직접 발생 조건은 확인됐다**. 두 번의 새 Native Grid 수신 모두 영상 출력 PTS가 오디오보다 약 0.69–0.70초 먼저 시작했고, 허용 경계 약 0.511초를 넘었다. 종료 경계와 전체 track 길이 차이는 허용 범위 안이었으며, 수신 시퀀스 손실이나 출력 바이트 손실도 관측되지 않았다.

오디오가 그 timestamp에서 시작한 더 근본적인 이유가 방송 원본의 트랙 시작인지, 해당 Grid Cache 응답의 시작점에 앞선 오디오가 없었던 것인지는 **UNVERIFIED**다. 따라서 생산 판정은 변경하지 않았다. 추가한 것은 사용자가 진단을 켰을 때만 동작하는 제한된 metadata timeline trace다.

## 빌드와 공개 방송 시험

| 항목 | 값 |
|---|---|
| 기준 `main` | `8becabd8375e3b81a6d9c0625ac2f43ebffaebe4` |
| 작업 브랜치 | `investigate/cinety-av-startup` |
| 실제 수신에 사용한 단일 파일 SHA-256 | `e9275db5ebc660a19aee8f4ce79154e87f2c03a72d2ae311b6f935e62f012528` |
| 최종 단일 파일 SHA-256 | `f3ef8a0c41d7ab94abc7f612399dd2230637c2b1d8f13392620dc38875583b8a` |
| 런타임 | Linux x86_64, Python 3.12.3, Streamlink 8.6.2 |
| 테스트 방송 | 공개 시네티 목록에서 확인한 `lymcall`, 방송 번호 `298406145` |
| 경로 | Native Grid 전용 (`--soop-grid-transport grid`), HLS fallback 사용 안 함 |

공개 목록의 `user_id`, 시네티 카테고리와 같은 방송 번호의 play URL을 대조했다. 진단 수신은 120초와 90초, 총 두 번으로 제한했다. 두 실행 모두 같은 coverage 오류로 끝나 반복을 중단했다. 120초 결과는 sampling 세부 개선 전 번들이었고, 90초 결과는 초당 수신 시각과 30초 비디오 timestamp 표본을 포함한다. 실제 수신에 쓴 `e927…` 번들 이후 최종 번들에서는 진단 표본을 audio/video별로 분리하고 비진단 출력 경로의 tuple 처리를 기존 비용에 가깝게 유지했다. 이 변경은 오프라인 회귀로 검증했지만, 반복된 같은 coverage 오류 뒤에는 요청한 재시도 상한을 지키기 위해 새 실방송을 추가하지 않았다. 수신 판정이나 미디어 변환은 바꾸지 않았다.

두 캡처 모두 H.264 POC Type 2, AAC-LC 44.1 kHz stereo였고, 현재 선택된 Grid 원본 스트림은 640×360이었다. FFprobe에서 H.264와 AAC가 모두 확인됐으며 두 파일의 FFmpeg 전체 decode가 성공했다. 비공개 TS 원본과 로그는 검증 후 삭제했고, 비식별 trace/summary만 `/tmp/soop-cinety-av-diagnostic/`에 남겼다.

## 처음 받은 Grid 메시지와 시간 변환

두 신규 실행의 첫 메시지는 모두 video IDR이었다. 첫 audio 메시지는 처음 몇 개의 video 메시지 뒤에 수신됐지만, 그 사이 Grid sequence는 연속이었다. 메시지들은 Cache 응답 초기에 짧은 시간 안에 도착했다.

| 실행 | 첫 video raw timestamp | 첫 audio raw timestamp | raw 차이 | 첫 video/audio 출력 PTS | 출력 차이 |
|---|---:|---:|---:|---:|---:|
| 120초 | 24,228,187,326,667 | 24,228,194,240,000 | 6,913,333 × 100ns | 90,000 / 152,220 | 62,220 ticks = 691.333ms |
| 90초 | 24,231,642,216,667 | 24,231,649,240,000 | 7,023,333 × 100ns | 90,000 / 153,210 | 63,210 ticks = 702.333ms |

Grid timestamp를 90 kHz PTS로 바꾸는 배율은 `90,000 / 10,000,000 = 0.009`다. 각 실행의 raw 차이에 이 배율을 적용하면 출력 PTS 차이와 반올림 오차 이내에서 일치한다. 첫 video와 audio의 실제 출력 호출 시각 차이는 각각 약 1.46ms와 1.43ms였으므로, 수신기가 0.7초 동안 오디오를 기다린 현상은 아니다. media timestamp가 이미 그렇게 정렬되어 있었고, Startup Buffer가 audio를 받은 뒤 버퍼를 풀면서 video/audio를 거의 연달아 출력했다.

Startup Buffer는 첫 시험에서 video 4개와 audio 1개(총 5개, 76,757 bytes), 재시험에서 video 3개와 audio 1개(총 4개, 48,415 bytes)를 보관한 뒤 해제했다. Video preroll 제외 수는 0, 종료 시 미출력 Pending Audio AU 수는 0이었다. 최초 audio는 mux가 시작된 뒤 바로 처리되어, 두 실행에서 종료 시 Pending Audio가 남지 않았다.

## H1–H5 가설 판정

| 가설 | 판정 | 근거 |
|---|---|---|
| H1 — 방송 원본에서 audio가 늦게 시작 | **UNVERIFIED** | 수신된 첫 audio의 원본 Grid timestamp가 첫 video보다 691–702ms 늦다. 그러나 수신 시작 이전의 방송 원본 audio 존재 여부를 볼 수 있는 원본 입력/송출 기준 자료는 없다. |
| H2 — Grid Join/Cache/Live 시작 중 앞부분 audio 누락 | **UNVERIFIED** | 최초 메시지열은 video부터 시작하고, Cache 첫 media 이후 Live 전환을 요청했다. 관측한 Grid sequence 불연속·missing frame은 0이지만, Cache 시작 경계 이전에 있어야 할 audio가 응답에서 빠졌는지는 이 정보만으로 증명할 수 없다. |
| H3 — timestamp 변환 또는 AAC sample clock 오류 | **REJECTED** (이번 두 실행) | raw track offset × 0.009가 출력 PTS offset과 일치한다. 두 실행 모두 audio timestamp 역행/누락 오류 없이 decode됐고, 측정된 sample-clock 누적 오차는 AU 허용 범위보다 훨씬 작았다. 다른 방송의 모든 clock 동작까지 일반화하는 판정은 아니다. |
| H4 — Startup Buffer/Pending Audio 처리 오류 | **REJECTED** (이번 두 실행) | 최초 메시지와 Buffer release 상태가 기록됐다. 모든 Startup Buffer 프레임을 replay했고 preroll 제외와 종료 Pending Audio가 0이었다. 출력 호출은 약 1.4ms 차이였지만 PTS offset은 그대로 보존됐다. |
| H5 — Coverage 모델이 시작 경계가 다른 track을 과도하게 거부 | **직접 원인 CONFIRMED; 정상 입력 과잉 거부 여부 UNVERIFIED** | 두 실행 모두 시작 offset이 edge를 넘었다. Coverage 함수는 source track의 진짜 시작점인지 cache에서 잃은 시작 구간인지 알 수 없으므로 이를 설명되지 않은 비대칭으로 거부한다. 이 동작은 현재 안전 규칙에 따른 것이지만, 실제 방송 원본의 의도된 track 시작을 입증할 기준 데이터가 없다. |

## 오류 조건과 EOF/drain

두 번째 수신의 종료 경계 값은 다음과 같다.

| 측정값 | 결과 |
|---|---:|
| audio 시작 − video 시작 | +63,210 ticks = 702.333ms |
| 허용 edge | 45,976 ticks = 510.844ms |
| video 종료 + cadence − audio 종료 (`coverage_delta`) | −22,216 ticks = −246.844ms |
| video/audio window 겹침 | 예 |
| video preroll / 미출력 audio | 0 / 0 |
| Grid sequence discontinuity / missing frame | 0 / 0 |

따라서 `update_coverage()`에서 `windows_overlap`은 참이고 duration delta도 edge 안이다. 실패를 일으킨 항목은 오직 `abs(video_start - audio_start) > edge`이며, `_preroll_start_matches()`는 discarded video preroll가 있어야 하고 audio가 video보다 먼저 시작해야 하므로 해당 사례를 설명하지 않는다. `update_startup_readiness()`는 startup retry가 켜진 경우의 별도 조기 판정이며, 이번 실행은 그 기능을 사용하지 않았다. 최종 예외는 `validate_media_output()`이 `av_track_span_status == incomplete`를 받은 결과다.

`reader_eof_observed=0` 및 `stream_output_drain_complete=0`은 이 시험에서 파일 바이트가 빠졌다는 뜻은 아니다. 두 실행 모두 `stream_emit_bytes == stream_reader_bytes == stream_buffer_accepted_bytes`, `stream_buffer_unaccepted_bytes=0`, `stream_output_bytes_drained=1`이었다. Coverage 예외가 Reader worker의 최종 오류로 전달되어 정상 EOF 대신 오류 종료가 됐고, `stream_output_drain_complete`는 정상 `duration_limit`/`byte_limit` 종료만 완료로 분류하므로 0으로 남았다. 즉 출력된 모든 바이트는 소비됐지만 수신기가 정상 EOF를 선언하지 않은 상태다.

## 600초 길이 차이

기존 세 방송의 보존 summary에는 `elapsed_seconds`와 최초·최종 output PTS가 있지만 원본 TS, packet-level timestamp, 30초 monotonic 표본은 삭제되어 있다. PTS span으로는 `rlarnrdus098` 약 615.0초 대 600.463초, `iamyeomi` 615.424초 대 600.539초, `love2877` 605.696초 대 600.512초가 계산된다. 이는 보고된 FFprobe TS 표시 길이 초과와 비슷한 크기지만, timestamp가 실제 수신 wall time보다 앞선 이유를 과거 자료만으로 분리할 수 없다.

이번 90초 실행에서 FFprobe는 video start/duration `1.000 / 91.249s`, audio `1.702 / 91.022s`, container duration `91.725s`를 보고했다. 진단 수신 구간은 90초였다. 최초 video 수신 뒤 29.974초에 raw/PTS media time이 31.268초 진행했고, 59.982초에는 61.269초 진행했다. media와 wall 사이의 lead는 각각 1.294초, 1.287초였으며, 두 표본 사이의 추가 차이는 약 −6.6ms였다. 이 짧은 표본에서는 일정한 초기 timestamp 선행분은 보이지만 누적 drift는 관측되지 않았다.

FFprobe container duration은 track의 PTS endpoint와 시작 시각을 이용한 길이이지, Streamlink 프로세스 wall time과 같은 값이 아니다. 현재 표본은 초기 cache/live 구간의 시간축 선행이 영향을 줄 수 있음을 보여주지만, 과거 세 방송의 5.5–15초 차이를 동일 원인으로 확정하기에는 표본 길이와 raw 자료가 부족하다. Cache 중복/재전송이나 sequence gap이 duration 차이를 만들었다는 증거는 없지만, 과거의 packet-level 자료가 없어 모든 원인을 배제할 수는 없다.

## 계측 변경과 검증

진단 디렉터리가 명시된 경우에만 `av-timeline.jsonl`을 생성한다. POSIX에서는 파일 생성 모드 `0600`을 요청한다. Windows 파일 접근은 디렉터리 ACL을 따른다. 로그는 최대 512 KiB / 2,048 records로 제한한다. 최초 128개 미디어 메시지에는 receive order, monotonic arrival, Grid sequence/raw timestamp, kind, payload 크기(내용 제외)를 기록한다. H.264 POC/IDR/slice/output PTS/DTS, AAC config/AU/sample/output PTS, startup/pending/preroll 상태, Cache/Live/recovery control event, A/V coverage 경계를 기록한다. 이후 audio와 video timestamp 대 monotonic 표본을 각각 30초마다 기록한다. 인증정보·URL·채널 식별정보·미디어 payload는 trace에 넣지 않는다. 진단이 비활성화되면 trace 객체·상태 사전·추가 도착 시각 측정을 만들지 않는다.

재현 자료:

- 비식별 trace/summary: `/tmp/soop-cinety-av-diagnostic/lymcall-298406145-120s/diagnostics/` 및 `.../lymcall-298406145-90s/diagnostics/`
- 두 실행 모두 FFmpeg 전체 decode exit code 0
- 90초 파일 FFprobe container duration 91.724566초
- 테스트 수신 종료 코드는 coverage 오류 때문에 1; PASS로 취급하지 않음
- TS 및 Streamlink 로그는 전체 decode/검사 후 삭제

검증:

- Focused tests: 20 passed, 5 skipped
- Source suite: 909 passed, 83 skipped
- Static bundle parity: 900 passed, 83 skipped; 단일 파일 전용 tests 9 passed
- Ruff check/format, compileall, deterministic build/check, SHA manifest, `git diff --check`: 통과
- 최종 배포 파일 SHA-256: `f3ef8a0c41d7ab94abc7f612399dd2230637c2b1d8f13392620dc38875583b8a`

최종 구현은 수신/coverage 판정을 바꾸지 않는다. 확인된 것은 진단 계측과 bundle parity뿐이다. 이 공개 실방송 실패와 기존 `main`의 Stable gate는 계속 실패/제한 상태로 남으며, 해결 완료로 승격하지 않는다.

## 다음 판정에 필요한 최소 증거

송출원 또는 권한 있는 진단 입력에서 capture 시작 전후 약 2초간의 원본 video/audio timestamp와 AU 존재 여부를 확보해야 H1과 H2를 나눌 수 있다. Grid 수신에서는 같은 2초 구간의 cache 요청 시작 frame, 첫 C748 메시지 순서·raw timestamp·arrival, Cache→Live 전환, audio/video별 30초 timestamp/monotonic 표본이 필요하다. 실제 audio가 source에 존재했지만 cache 응답에 없었다면 H2, source track 자체가 해당 시각에 시작했다면 H1이다.

Coverage를 완화하려면 먼저 정상 소스에서 의도된 비대칭 track 시작을 증명하는 fixture와, 같은 수신 trace에서 실제 audio prefix가 빠진 경우를 구별하는 별도 증거가 필요하다. 현재 데이터만으로 허용 경계를 늘리거나 `media_track_coverage_incomplete`를 통과로 바꾸는 것은 정당화되지 않는다.
