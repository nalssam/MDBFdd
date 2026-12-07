# 뚝딱 처리 엔진 (backend) 규격

Electron 앱(`app/`)이 파이썬 워커 하나를 띄워 놓고 JSON Lines로 대화한다.
모든 이미지·문서 처리는 **이 PC 안에서만** 한다(학생 사진이 밖으로 나가지 않게).

## 실행

```
%LOCALAPPDATA%\mdbf-ttukttak\pyrt\python.exe -s -X utf8 -u backend\worker.py
```

(0.3.2부터: python.org의 공식 윈도우용 Python을 `pyrt`에 풀어 그 `python.exe`를 바로 쓴다. 0.3.1까지 쓰던
`venv\Scripts\python.exe`는 `pyrt`가 없을 때만 쓴다. `pyrt`의 Python은 환경 변수 `PYTHON*`를 보지 않으므로
인코딩은 `-X utf8`로 준다. 사용자 계정의 라이브러리 폴더(`%APPDATA%\Python\Python313\site-packages`)는
`python313._pth`만으로는 꺼지지 않으므로 늘 `-s`를 붙여 켠다.)

- stdin: 요청 (한 줄에 JSON 하나, UTF-8)
- stdout: 응답·이벤트 (한 줄에 JSON 하나, UTF-8). **stdout에는 JSON 말고 아무것도 쓰지 않는다.** 로그는 stderr.
- 시작하면 `{"event":"ready","version":"0.3.2"}` 한 줄을 보낸다.
- `plan`, `ping`은 `run`이 도는 중에도 답한다. `run`은 한 번에 하나씩 순서대로 처리한다.
  (예외: PDF를 다시 쓰는 동안 — 용량 줄이기, 큰 PDF 모으기 — 은 그 호출이 끝난 뒤에 답한다.
  큰 스캔 문서면 몇 초 걸린다.)

수동 테스트용 CLI (워커와 같은 함수를 부른다):

```
python backend\cli.py plan [--intent <action>] [--no-hint] [--no-merge-many] <파일·폴더...>
python backend\cli.py run <action> <파일...> [--opt key=value ...]
python backend\cli.py actions
```

## 요청

### plan — 떨어진 파일을 보고 무엇을 할지 정한다

```json
{"id": 1, "cmd": "plan", "paths": ["C:\\...\\사진.jpg", "C:\\...\\폴더"],
 "intent": "cutout", "hint": true, "merge_many": true}
```

| 필드 | 기본값 | 뜻 |
|---|---|---|
| `paths` | (필수) | 떨어진 파일·폴더. 폴더는 안의 파일로 펼친다(숨김·임시 파일 제외). 같은 파일이 두 번 들어오면 한 번만 센다. |
| `intent` | 없음 | 선생님이 **이미 고른** 일: `cutout` \| `upscale` \| `face_blur` \| `images_to_pdf` \| `diet` \| `coloring` \| `mural`. (파일을 캐릭터 위에 바로 놓았을 때.) 그 밖의 값은 없는 것으로 친다. `diet`만 사진이 아닌 문서도 받는다(R7). |
| `hint` | `true` | `false`면 사진을 분류하지 않는다 → 질문 그룹의 `recommended`가 `null`. `false`일 때만 꺼진다. |
| `merge_many` | `true` | 사진·PDF가 2개 이상이면 묻지 않고 바로 PDF 하나로 모은다(앱 설정 `mergeMany`). `false`일 때만 꺼진다. |

응답은 한 줄:

```json
{"id": 1, "ok": true, "groups": [ ... ], "skipped": [{"file": "C:\\...\\x.exe", "reason": "아직 못 하는 파일이에요"}]}
```

`groups`의 원소는 두 가지다.

**① 바로 하는 일** — 앱이 그대로 `run`에 넘긴다.

```json
{"action": "images_to_pdf", "actor": "mongi", "label": "PDF로 모으기",
 "files": ["C:\\...\\1.jpg", "C:\\...\\2.jpg"],
 "alternatives": [{"action": "cutout", "label": "누끼 따기", "actor": "pili"},
                  {"action": "upscale", "label": "해상도 키우기", "actor": "buni", "note": "큰 사진 1장은 못 키워요"},
                  {"action": "face_blur", "label": "얼굴 블러", "actor": "dangi"}]}
```

바로 하는 일 가운데 **고를 것이 남은 일**에는 `needs`가 붙는다. 지금은 `mural`(협동화)뿐이다:
`"needs": "grid"`이면 앱은 `grids`를 보여 주고 하나를 고르게 한 뒤 `options: {cols, rows}`를 넣어 `run`한다
(고르기 전에는 실행하지 않는다).

```json
{"action": "mural", "actor": "grad", "label": "협동화",
 "files": ["C:\\...\\우리반.jpg"],
 "needs": "grid",
 "grids": [{"key": "2x2", "cols": 2, "rows": 2, "label": "2×2 · 4조각", "note": "종이에 꽉 차요", "warn": false, "recommended": false},
           {"key": "4x3", "cols": 4, "rows": 3, "label": "4×3 · 12조각", "note": "", "warn": false, "recommended": false},
           {"key": "4x5", "cols": 4, "rows": 5, "label": "4×5 · 20조각", "note": "종이에 꽉 차요", "warn": false, "recommended": true},
           "… 모두 9개"],
 "alternatives": [{"action": "cutout", "label": "누끼 따기", "actor": "pili"}, "…"]}
```

| `grids`의 원소 | |
|---|---|
| `key` | `"4x3"` (가로 조각 수 x 세로 조각 수). `run`의 `options.grid`로 그대로 써도 된다 |
| `cols`, `rows` | 가로·세로 조각 수 |
| `label` | 화면에 그대로 보이는 이름 `"4×3 · 12조각"` |
| `note` | 덧붙일 말: `"종이에 꽉 차요"` \| `"조각이 작게 나와요"` \| `"조각이 길쭉해요"` \| `""` |
| `warn` | `true`면 권하지 않는 모양(`"조각이 길쭉해요"`: 조각의 긴 변이 짧은 변의 2배 초과). 고를 수는 있다 |
| `recommended` | 9개 중 딱 하나만 `true`: 종이에 잘 맞는 것 가운데 20조각에 가장 가까운 것. 사진이 아주 길어서(가로가 세로의 약 2.7배 초과, 또는 세로가 가로의 약 2.5배 초과) 9개가 모두 `warn`이면 그중 20조각에 가장 가까운 것이 `recommended`이고, 그 항목의 `warn`도 `true`로 남는다 |

늘 9개이고 순서는 `2x2, 3x3, 4x3, 4x4, 4x5, 5x4, 5x5, 6x5, 5x6`이다. **첫 사진**의 가로·세로 크기(EXIF 회전을
적용한, 눈에 보이는 방향)만 보고 정한다. 계획할 때 얼굴은 세지 않는다. 사진이 여러 장이어도 `grids`는 하나이고
고른 격자가 모든 사진에 쓰인다.

**② 질문 (`"action": "ask"`)** — 아무것도 실행하지 않는다. 선생님이 `choices` 중 하나를 고르면
앱이 `{action: 고른 것, files: 이 그룹의 files}`로 `run`을 부른다.

```json
{"action": "ask", "kind": "image", "actor": "mongi",
 "files": ["C:\\...\\사진.jpg"],
 "question": "사진 1장으로 뭘 해드릴까요?",
 "choices": [{"action": "cutout", "label": "누끼 따기", "actor": "pili"},
             {"action": "upscale", "label": "해상도 키우기", "actor": "buni",
              "note": "이미 큰 사진이라 못 키워요", "disabled": true},
             {"action": "face_blur", "label": "얼굴 블러", "actor": "dangi"},
             {"action": "images_to_pdf", "label": "PDF로 만들기", "actor": "mongi"},
             {"action": "diet", "label": "용량 줄이기", "actor": "rope"},
             {"action": "coloring", "label": "컬러링 도안", "actor": "pencil"},
             {"action": "mural", "label": "협동화", "actor": "grad"}],
 "recommended": "face_blur",
 "too_big": ["C:\\...\\사진.jpg"],
 "grids": ["… 위의 mural 그룹과 같은 9개"]}
```

```json
{"action": "ask", "kind": "pdf", "actor": "mongi", "files": ["C:\\...\\a.pdf"],
 "question": "PDF로 뭘 해드릴까요?",
 "choices": [{"action": "pdf_to_images", "label": "이미지로 바꾸기", "actor": "mongi"},
             {"action": "pdf_compress", "label": "용량 줄이기", "actor": "rope"}]}
```

| 질문 그룹 필드 | |
|---|---|
| `kind` | `"image"`(사진) \| `"pdf"`(PDF 1개, `merge_many: false`면 여러 개) |
| `actor` | 질문하는 캐릭터. 늘 `"mongi"` |
| `question` | 화면에 그대로 보이는 문장. 사진은 `"사진 N장으로 뭘 해드릴까요?"` |
| `choices` | 고를 수 있는 것. 사진은 늘 `cutout`, `upscale`, `face_blur`, `images_to_pdf`, `diet`, `coloring`, `mural` 순서(actor `pili`, `buni`, `dangi`, `mongi`, `rope`, `pencil`, `grad`) |
| `recommended` | `kind: "image"`에만 있다. 우리가 고른다면 이것(`choices` 중 한 `action`) 또는 `null`(`hint: false`) |
| `too_big` | `kind: "image"`에만 있다. `files` 가운데 `upscale`이 못 하는(긴 변 1600px 초과) 사진들. 앱은 질문에 사진이 더해지거나 빠질 때 이것으로 분이(`upscale`)의 note / disabled를 다시 맞춘다 |
| `grids` | `kind: "image"`에만 있다. `mural`을 골랐을 때 보여 줄 격자 9개(위 `needs: "grid"`와 같은 모양, `files`의 첫 사진 기준). 다시 `plan`하지 않고 바로 격자를 물을 수 있게 미리 넣어 둔다. 고른 뒤 `run`은 `{action: "mural", files, options: {cols, rows}}` |

**actor**: `pili`(필이), `buni`(분이, 파랑), `dangi`(당이, 분홍), `mongi`(몽이)와, 0.3.0에서 생긴 모습 셋 —
`rope`(용수철 위 필이: 용량 줄이기), `pencil`(붓을 든 당이: 컬러링 도안), `grad`(넷이 다 같이: 협동화).
id는 0.3.0 그대로이고, 0.3.1에서 그림과 앱이 보여 주는 이름만 바뀌었다(`pencil` → 당이, `grad` → 다 같이).
0.2.0과 달라진 점: `upscale`은 `buni`, `face_blur`는 `dangi`가 한다(둘이 바뀌었다). `pdf_compress`, `hwp_slim`은 `rope`.

**choice / alternative 객체**: `{"action", "label", "actor"}` + 선택 필드

- `note`: 그 작업에 덧붙일 짧은 한국어(예: `"큰 사진 4장은 못 키워요"`).
- `disabled: true`: 이 파일들로는 할 수 없는 작업(고르지 못하게 한다).
- 지금은 `upscale`에만 붙는다. 긴 변이 1600px을 넘는 사진은 키우지 않기 때문이다:
  일부만 넘으면 `note`(`"큰 사진 N장은 못 키워요"`)만, 전부 넘으면 `note` + `disabled`.
  헤더의 크기만 읽어서 정한다(분류 없음).
  질문(R3)에서는 하나 더: 사진들이 로고·그림으로 보이지 않으면(`recommended`가 `upscale`이 아니면)
  `note: "로고·그림에 좋아요. 사진은 그림처럼 바뀌어요"`를 붙인다(위의 note가 없을 때만).
- 사진이 딱 1장일 때 `images_to_pdf`의 `label`은 `"PDF로 만들기"`다(모을 것이 없으므로).

**그룹 순서**: 바로 하는 일이 먼저(각 그룹의 첫 파일이 떨어진 순서대로), 질문은 맨 뒤.
`files` 안의 순서는 떨어진 순서(폴더 안은 이름순)다.

**`skipped`**: 쓸 수 없는 파일과 이유(없는 파일, 빈 폴더, 모르는 형식, 열 수 없는 이미지,
암호 걸린·손상된 문서). 사진은 분류를 하지 않는 경우에도 헤더를 읽어 보고 거른다.
(머리 부분이 멀쩡한 잘린 한글 문서는 여기서 걸러지지 않고 실행할 때 오류로 알린다.)
폴더 하나에서 파일을 2000개까지만 읽고, 넘으면 `"파일이 너무 많아서 앞의 2000개만 했어요"`로 알린다.
폴더 전체에 대한 항목(빈 폴더, 너무 많은 파일)은 `"folder": true`가 붙고 `file`이 그 폴더다.
앱은 이런 항목을 "N개는 …" 없이 먼저 말한다.

**폴더 안의 예전 결과**: 결과는 원본 옆에 생기므로, 같은 폴더를 다시 떨어뜨리면 지난번 결과가 함께 들어 있다.
폴더를 펼칠 때(손으로 고른 파일은 건드리지 않는다) 원본이 같은 폴더에 있는 우리 결과는 빼고
`skipped`에 `"전에 만든 결과라서 뺐어요"`로 알린다. 우리가 그 이름과 확장자로 쓰는 것만 해당한다:

| 결과 | 옆에 있어야 하는 원본 |
|---|---|
| `{이름}_모음.pdf`, 예전 이름 `{이름}_합침.pdf` | 이미지나 PDF |
| 예전 이름 `{이름}_묶음.pdf` | 이미지 |
| `{이름}_압축.pdf` | PDF |
| `{이름}_압축.hwp` / `{이름}_압축.hwpx` | `.hwp`는 `{이름}.hwp` 옆일 때만. `.hwpx`는 한글 파일(`.hwp`든 `.hwpx`든) 옆이면 |
| `{이름}_압축.jpg\|jpeg\|jfif\|jpe\|png` | 이미지 |
| `{이름}_압축.pptx\|ppsx\|docx\|xlsx\|xlsm` | **확장자가 같은** 오피스 파일(`보고서_압축.docx`는 `보고서.docx` 옆일 때만. `보고서.pptx` 옆이면 선생님 파일로 본다) |
| `{이름}_누끼.png`, `{이름}_4배.png`, `{이름}_블러.jpg\|png` | 이미지 |
| `{이름}_도안.png` | 이미지 |
| `{이름}_협동화_{가로}x{세로}.pdf`, `{이름}_협동화_{가로}x{세로}_지도.png` | 이미지 |
| `{이름}.pdf` | 한글·오피스 파일. 이미지 옆이면 **우리 표식이 있을 때만**(사진 1장 "PDF로 만들기") |
| `{이름}.jpg` | PDF(한 쪽 PDF → 이미지)나 JPG가 아닌 이미지(JPG로 바꾸기) 옆이고 **우리 표식이 있을 때만** |
| `{이름}_이미지\{이름}_NN.jpg` | 한 단계 위 폴더의 `{이름}.pdf` |

이름 끝의 ` (n)`은 떼고 본다. 원본이 없으면(결과만 모아 둔 폴더) 그대로 쓴다.
`intent`가 무엇이든 같다(`diet`로 폴더를 다시 놓아도 `_압축` 결과를 또 줄이지 않고, `coloring`으로 놓아도
`_도안`·`_지도` 그림을 다시 도안으로 만들지 않는다). 하나만 다르다: `intent`가 `diet`이면 원본과 이름이 같은
`{이름}.pdf`(한글·오피스 파일 옆이든, 표식이 있는 채로 이미지 옆이든)는 **빼지 않고** `pdf_compress`로 보낸다.
줄이려는 파일이 바로 그 PDF일 수 있고, 결과 이름(`{이름}_압축.pdf`)이 겹치지도 않기 때문이다.

**표식**: 원본과 이름이 같은 결과는 이름만으로는 선생님이 직접 만든 파일과 구별할 수 없어서, 만들 때
`mdbf-ttukttak`이라고 적어 둔다 — `images_to_pdf`가 만든 PDF의 문서 정보 `creator`, `to_jpg`와
`pdf_to_images`가 만든 JPG의 EXIF `Software`. 표식이 없는 같은 이름 쌍은 둘 다 그대로 쓴다
(파일 시간으로 짐작하지 않는다: 나중에 고친 사진이 "결과"로 몰려 빠지면 안 되기 때문이다).

**블러한 사진은 거꾸로다**: `intent`가 없거나 `images_to_pdf`일 때(모으거나 물어볼 때) `{이름}_블러`가 원본 옆에 있으면
블러한 쪽(여러 개면 가장 나중 것)을 쓰고 **원본을** `"블러한 사진이 있어서 원본은 뺐어요"`로 뺀다.
블러한 사진의 원본이 그 자체로 같은 이름 결과이면(HEIC → `사진.jpg` → `사진_블러.jpg`,
한 쪽 PDF → `문서.jpg` → `문서_블러.jpg`) 블러한 쪽이 그 맨 처음 원본(HEIC, PDF)을 대신한다.
여러 쪽 PDF의 `{이름}_이미지` 안에서 블러한 쪽들은 그 `_이미지` 폴더를 놓았을 때 쓰인다(위 폴더를 놓으면 PDF가 쓰인다).
블러해 둔 폴더를 PDF로 모을 때 얼굴이 그대로 나가지 않게 하려는 것이다. 사진 작업을 골라 놓은 경우
(`cutout`, `upscale`, `face_blur`, `diet`, `coloring`, `mural`)에는 원본을 쓰고 블러한 쪽을 뺀다.

### run — 정해진 action을 실행한다

```json
{"id": 2, "cmd": "run", "action": "cutout", "files": ["C:\\...\\사진.png"], "options": {}}
```

같은 `id`를 단 이벤트를 흘려보낸다:

```json
{"id": 2, "event": "progress", "file": "C:\\...\\사진.png", "index": 0, "total": 1, "pct": 20, "msg": "누끼 따는 중"}
{"id": 2, "event": "result", "file": "C:\\...\\사진.png", "sources": ["C:\\...\\사진.png"],
 "outputs": ["C:\\...\\사진_누끼.png"], "action": "cutout", "actor": "pili", "label": "누끼 따기",
 "detail": "640×480, 1.2MB",
 "alternatives": [{"action": "upscale", "label": "해상도 키우기", "actor": "buni"},
                  {"action": "face_blur", "label": "얼굴 블러", "actor": "dangi"},
                  {"action": "images_to_pdf", "label": "PDF로 만들기", "actor": "mongi"},
                  {"action": "to_jpg", "label": "JPG로 바꾸기", "actor": "mongi"}]}
{"id": 2, "event": "error", "file": "C:\\...\\깨진.jpg", "message": "이미지를 열 수 없어요"}
{"id": 2, "ok": true, "done": true, "count": 1, "errors": 0, "unchanged": 0}
```

마지막 줄: `count`는 결과 파일이 생긴 `result`의 수, `errors`는 `error`의 수, `unchanged`는 아래 "그대로 둔" 결과의 수.

**그대로 둔 파일 (`unchanged`)** — 용량 줄이기(`diet`, `pdf_compress`, `hwp_slim`)에서 이미 작거나 줄여도 얻는
것이 없으면 아무것도 쓰지 않는다. 이것은 오류가 **아니다**. `error`가 아니라 `outputs`가 빈 `result`로 알린다:

```json
{"id": 5, "event": "result", "ok": true, "unchanged": true, "file": "C:\\...\\작은.jpg",
 "sources": ["C:\\...\\작은.jpg"], "outputs": [],
 "action": "diet", "actor": "rope", "label": "용량 줄이기",
 "detail": "이미 작아서 그대로 뒀어요 (296KB)", "alternatives": [ ... ]}
{"id": 5, "ok": true, "done": true, "count": 0, "errors": 0, "unchanged": 1}
```

- `unchanged: true`와 `ok: true`는 이 경우에만 붙는다(보통의 `result`에는 두 필드가 없다).
- `detail`이 화면에 보일 문장이다: `"이미 작아서 그대로 뒀어요 (296KB)"`, 그림이 없는 문서는 `"줄일 그림이 없는 문서예요"`.
- 앱은 빨간 오류가 아니라 중립적인 메모로 보여 준다. 열어 볼 결과 폴더는 없다.

- 파일 하나가 실패해도 나머지는 계속한다(`error` 이벤트 후 진행).
- 여러 파일이 결과 하나로 합쳐지는 action(`pdf_merge`, `images_to_pdf`)은 `result` 이벤트가 **하나**이고
  `file: null`, `sources`에 넣은 파일 전체. `progress`도 `file: null, index: 0, total: 1`.
  하나라도 못 여는 파일이 있으면 통째로 실패한다(`error`의 `message`가 `‘파일이름’: 이유`).

```json
{"id": 3, "event": "progress", "file": null, "index": 0, "total": 1, "pct": 20, "msg": "PDF로 모으는 중 (2/4)"}
{"id": 3, "event": "result", "file": null, "sources": ["C:\\...\\1.jpg", "C:\\...\\a.pdf", "C:\\...\\2.png", "C:\\...\\b.pdf"],
 "outputs": ["C:\\...\\1_모음.pdf"], "action": "pdf_merge", "actor": "mongi", "label": "PDF로 모으기",
 "detail": "4개 → 9쪽, 33.8MB → 1.8MB (10MB 넘어서 줄였어요)", "alternatives": []}
{"id": 3, "ok": true, "done": true, "count": 1, "errors": 0, "unchanged": 0}
```

- `msg`, `label`, `message`, `detail`은 화면에 그대로 보이는 짧은 한국어.
- `result`의 `label`은 action의 label이다. 예외 하나: 사진 1장으로 `images_to_pdf`를 하면 `"PDF로 만들기"`.

**`result`의 `alternatives`** — 같은 원본(`sources`)으로 할 수 있는 다른 일. 파일을 열거나 분류하지 않고
정한다(확장자와 크기만 본다). 앱은 고른 alternative를 그 결과의 `sources`로 `run`한다.

| 결과 | alternatives |
|---|---|
| 사진 한 장씩 하는 일(`cutout`, `upscale`, `face_blur`, `to_jpg`) | 나머지 사진 작업(`cutout`, `upscale`, `face_blur`, `images_to_pdf`"PDF로 만들기") + JPG가 아니면 `to_jpg` |
| 사진으로 한 `diet`, `coloring`, `mural` (그대로 둔 결과 포함) | 위와 같은 넷(`cutout`, `upscale`, `face_blur`, `images_to_pdf`) + JPG가 아니면 `to_jpg`. 새로 생긴 셋(`diet`, `coloring`, `mural`)은 alternatives에 **나오지 않는다** |
| 오피스 파일로 한 `diet` | 없음 `[]` |
| 사진만 모은 PDF | `cutout`, `upscale`, `face_blur` + JPG가 하나도 없으면 `to_jpg` |
| PDF만 모은 PDF | `pdf_to_images`, `pdf_compress` |
| 사진과 PDF를 함께 모은 PDF | 없음 `[]` |
| `pdf_compress` / `pdf_to_images` | 서로 |
| `hwp_to_pdf` | 원본이 10MB 초과면 `hwp_slim`, 아니면 없음 |
| `hwp_slim` | `hwp_to_pdf` |
| `office_to_pdf` | 없음 |

### 그 밖

- `{"id": 3, "cmd": "ping"}` → `{"id": 3, "ok": true}`
- `{"id": 4, "cmd": "shutdown"}` → 정리(한글·오피스 COM 종료) 후 프로세스 종료

## action 목록

`label`의 원본은 `backend/ttukttak/config.py`의 `ACTIONS` 하나뿐이다(앱의 표는 이것을 따라 적는다).

| action | actor | label | 하는 일 | 결과 파일 이름 |
|---|---|---|---|---|
| `cutout` | pili | 누끼 따기 | 배경 제거, 투명 PNG, 여백 잘라냄 | `{이름}_누끼.png` |
| `upscale` | buni | 해상도 키우기 | 4배 고해상도. 긴 변 1600px 이하만 | `{이름}_4배.png` |
| `face_blur` | dangi | 얼굴 블러 | 모든 얼굴 찾아 블러 | `{이름}_블러.{jpg\|png}` |
| `images_to_pdf` | mongi | PDF로 모으기 (1장이면 "PDF로 만들기") | 이미지 1장 이상 → PDF 하나(한 장이 한 쪽) | `{첫 파일 이름}_모음.pdf` (1장이면 `{이름}.pdf`) |
| `pdf_merge` | mongi | PDF로 모으기 | **PDF와 이미지** 2개 이상 → PDF 하나(이미지는 한 쪽이 된다) | `{첫 파일 이름}_모음.pdf` |
| `to_jpg` | mongi | JPG로 바꾸기 | HEIC/PNG/WEBP/BMP 등 → JPG | `{이름}.jpg` |
| `hwp_to_pdf` | mongi | PDF로 바꾸기 | HWP/HWPX → PDF (한글 COM). 파일마다 PDF 하나 | `{이름}.pdf` |
| `office_to_pdf` | mongi | PDF로 바꾸기 | PPT(X)/DOC(X)/XLS(X) → PDF (오피스 COM) | `{이름}.pdf` |
| `pdf_compress` | rope | 용량 줄이기 | PDF 안의 그림을 줄여 목표 이하로 | `{이름}_압축.pdf` |
| `hwp_slim` | rope | 용량 줄이기 | HWP/HWPX 안의 그림을 줄인 문서 하나(한글 COM). **0.3.0부터 PDF는 만들지 않는다** | `{이름}_압축.{hwp\|hwpx}` |
| `diet` | rope | 용량 줄이기 | 사진, 또는 PPTX/DOCX/XLSX(PPSX, XLSM 포함) 안의 그림을 줄인다. 오피스를 띄우지 않는다 | `{이름}_압축.{jpg\|png}` / `{이름}_압축.{pptx\|docx\|xlsx…}` |
| `coloring` | pencil | 컬러링 도안 | 사진 → 흰 종이에 검은 선만 남긴 색칠 도안. A4 300dpi(긴 변 3508px), 사진이 누워 있으면 가로 | `{이름}_도안.png` |
| `mural` | grad | 협동화 | 사진 → 도안 → 가로×세로 조각으로 나눠 조각마다 A4 한 장. `options.cols`, `rows` 필수 | `{이름}_협동화_{가로}x{세로}.pdf`, `{이름}_협동화_{가로}x{세로}_지도.png` |
| `pdf_to_images` | mongi | 이미지로 바꾸기 | PDF 쪽마다 JPG | 1쪽이면 `{이름}.jpg`, 여러 쪽이면 `{이름}_이미지\{이름}_01.jpg…` |

`pdf_merge`, `images_to_pdf`는 하나라도 넣지 못하는 파일이 있으면 통째로 실패하고, `message`는 늘
`‘파일이름’: 이유`다. 쪽 순서는 폴더별로 묶어서(폴더 이름순) 그 안에서 파일 이름 자연 정렬이다.

`options` (모두 선택)

| action | options |
|---|---|
| `pdf_merge`, `images_to_pdf` | `keep_order: true` 넣은 순서 그대로(기본은 폴더별로, 그 안에서 파일 이름 자연 정렬: `2` < `10`), `compress: false` 커도 줄이지 않음, `target_bytes` |
| `hwp_to_pdf` | `compress: false`, `target_bytes` |
| `pdf_compress` | `target_bytes`, `flatten: true` 쪽마다 그림 한 장으로 바꾼다(글자 선택·검색이 안 된다. 요청했을 때만) |
| `hwp_slim`, `diet` | `target_bytes` |
| `coloring` | `line`: `"thin"` \| `"normal"`(기본) \| `"bold"` 선 굵기, `detail`: `"simple"` \| `"normal"`(기본) \| `"detailed"` 선의 양. 모르는 값은 `normal` |
| `mural` | **`cols`, `rows`(필수)**: 위 9개 격자 중 하나(또는 `grid: "4x3"`). `per_sheet`: `1`(기본, A4 한 장에 한 조각) \| `2` \| `4` |
| `pdf_to_images` | `dpi`(150), `quality`(90) |
| `to_jpg` | `quality`(92) |
| `cutout` | `model`, `max_bytes`(0이면 제한 없음) |

"첫 파일"은 정렬한 뒤의 첫 파일이다.

공통 규칙

- 결과는 **원본과 같은 폴더**에 저장. 쓸 수 없는 곳이면 `%USERPROFILE%\Downloads\몽당분필 뚝딱\`.
- 원본은 절대 고치지 않는다. 같은 이름이 있으면 `이름 (2).pdf`처럼 번호를 붙인다.
- 용량 기준: `LIMIT = 10_000_000`바이트 초과면 "크다". 줄일 때 목표는 `TARGET = 9_500_000`바이트 이하.
  (`options.target_bytes`로 바꿀 수 있다.)
- **시키지 않아도 줄이는 경우**: `pdf_merge`, `images_to_pdf`, `hwp_to_pdf`가 만든 PDF가 `LIMIT`을 넘으면
  `pdf_compress`와 같은 방법으로 `TARGET` 이하로 줄여서 내놓는다(`options.compress: false`면 그대로 둔다).
  `detail`에 적는다:
  - 줄였을 때 `"3개 → 9쪽, 33.8MB → 1.8MB (10MB 넘어서 줄였어요)"`, `"30장, 30.6MB → 5.6MB (10MB 넘어서 줄였어요)"`
  - 목표에 못 미쳤을 때 `"… 33.8MB → 12.1MB (더는 못 줄였어요, 목표 9.5MB)"`
  - 줄이지 못했을 때 `"… 33.8MB (10MB가 넘지만 더 줄일 수 없었어요)"` — 이때도 결과는 그대로 나온다.
    줄이기가 실패해서 모으기·바꾸기가 실패하는 일은 없다.
  - 줄이는 동안의 `progress`는 `msg: "10MB가 넘어서 용량 줄이는 중"`.

## 0.3.0에서 생긴 일들

### 용량 줄이기 (`diet`, `pdf_compress`, `hwp_slim`)

셋 다 actor `rope`, label `"용량 줄이기"`, 결과 이름은 `{이름}_압축.{확장자}`다. 파일 종류에 따라 action이 다르다.

| 넣은 파일 | action | 결과 |
|---|---|---|
| JPG | `diet` | `_압축.jpg`(원래 확장자 그대로). 긴 변 4000px, 품질 85부터, 그래도 크면 단계적으로 더 |
| PNG | `diet` | `_압축.png`. 먼저 화질 손실 없는 방법, 큰 사진은 픽셀 수를 줄인다(투명은 그대로) |
| HEIC / WebP / BMP / TIFF / GIF(한 장) | `diet` | `_압축.jpg`. 투명이 있거나 로고·도표 같은 그림이면 `_압축.png`. 움직이는 GIF·WebP·PNG와 여러 쪽 TIFF는 오류(첫 장만 남기지 않는다) |
| PPTX / PPSX / DOCX / XLSX / XLSM | `diet` | 같은 확장자. 안의 그림만 쓰이는 크기에 맞춰 줄인다(220 → 72dpi 단계). 글·도형·벡터 그림·동영상은 그대로 |
| PDF | `pdf_compress` | `_압축.pdf`. 쪽 수 그대로 |
| HWP / HWPX | `hwp_slim` | `_압축.hwp` / `_압축.hwpx`. 한글의 "그림 용량 줄이기"(220 → 72dpi 단계), 쪽 수가 달라지면 버린다. 한글을 쓸 수 없는 PC에서는 HWPX만 zip 안에서 직접 줄이고, HWP는 오류 |

- 목표는 `TARGET`(9.5MB) 이하(`options.target_bytes`). 끝까지 줄여도 넘으면 가장 작은 것을 내놓고
  `detail`에 `"(더는 못 줄였어요, 목표 9.5MB)"`를 붙인다.
- 이미 `LIMIT` 아래인 파일은 살짝만 줄여 보고, 얻는 것이 적으면(사진 20%, 문서 10% 미만) **그대로 둔다** →
  `unchanged` 결과. 300KB 미만 사진과 1MB 미만 문서는 열어 보지도 않고 그대로 둔다.
- 결과가 원본보다 커지는 일은 없다. 사진의 EXIF는 남기되 **GPS 위치는 지운다**. 회전은 픽셀에 적용한다.
- `detail` 예: `"13.9MB → 2.0MB (긴 쪽 8000 → 4000px)"`, `"29.3MB → 6.3MB (그림 11개 중 11개 줄임)"`.
- 오류 `message` 예: `"옛 형식(.ppt) 문서는 줄일 수 없어요. 파워포인트에서 .pptx로 저장한 뒤 다시 넣어 주세요"`
  (`.doc` → 워드 `.docx`, `.xls` → 엑셀 `.xlsx`), `"암호가 걸린 문서예요. 암호를 풀고 다시 넣어 주세요"`,
  `"전자 서명이 들어 있는 문서라 줄이지 않았어요"`(오피스), `"전자 서명이 들어 있는 PDF라 줄이지 않았어요"`,
  `"움직이는 그림은 줄일 수 없어요"`, `"여러 쪽짜리 그림은 줄일 수 없어요"`(TIFF),
  `"이 문서의 그림(BMP 등)은 한글이 있어야 줄일 수 있어요"`(한글을 쓸 수 없는 PC에서, 목표보다 큰 HWPX의 그림이 JPG·PNG가 아닐 때),
  `"그림이 거의 없는 PDF라 더 줄이지 못했어요 (12.3MB)"`, `"그림을 줄여도 용량이 거의 그대로예요"`.
- `progress`의 `msg`: `"사진 여는 중"`, `"용량 줄이는 중"`, `"그림 용량 줄이는 중"`, `"줄인 문서 확인하는 중"`, `"저장하는 중"`.
- 오피스 문서에서 바둑판식으로 깔린 그림(도형 채우기의 "질감으로 바둑판식 배열", 엑셀 시트 배경)은 픽셀 수를 바꾸지 않고
  다시 눌러 담기만 한다(바둑판 한 칸의 크기가 픽셀 수와 dpi를 따르기 때문). 다시 담는 그림은 원래의 dpi 표시를 지닌다.

### 컬러링 도안 (`coloring`)

- 사진마다 `{이름}_도안.png` 하나: 8비트 회색(거의 흑백), 300dpi 표시, 긴 변 3508px(A4의 긴 변). 사진의 가로세로 비율과 방향을 그대로 따른다(A4 비율로 자르거나 채우지 않는다).
- 선 따는 모델(informative-drawings contour, 묶음에 포함)과 얼굴 찾기(YuNet)를 쓰고, 주인공과 배경을 가르는 데
  IS-Net(처음 쓸 때 내려받음, 약 180MB)을 쓴다. IS-Net을 받지 못해도 도안은 나온다(배경 정리만 덜 된다).
  내려받기에 실패하면 10분 동안은 다시 시도하지 않는다(사진마다 기다리지 않도록). 그 뒤 첫 작업에서 다시 받아 본다.
- 짧은 변이 32px 미만이면 `error` `"사진이 너무 작아요. 더 큰 사진으로 해 주세요"`, 긴 변이 짧은 변의 32배를 넘으면
  `"사진이 너무 길쭉해요. 다른 사진으로 해 주세요"`. 협동화도 같다.
- `detail`: `"A4 도안 2806×3508, 329KB"`. 사진에 대해 알릴 것이 있으면 마침표 뒤에 문장이 붙는다:
  `"A4 도안 2806×3508, 329KB. 사람이 많아서 한 명 한 명이 작아요. 협동화(여러 장으로 나누기)로 만들면 얼굴이 더 또렷해요."`
  (너무 작은 사진, 어두운 사진, 선을 거의 못 찾은 사진, 너무 복잡한 사진, 얼굴이 작은 사진, 사람이 많은 사진.)
  이것은 경고일 뿐 결과는 정상이다.
- `progress`의 `msg`: `"사진 여는 중"` → (`"처음이라 준비물 챙기는 중"`, 받는 동안 `"처음이라 준비물 챙기는 중 (37%)"`) → `"사진 살펴보는 중"` → `"선 따는 중"` →
  `"선 다듬는 중"` → `"도안 그리는 중"` → `"저장하는 중"`.
- 선(0.3.1부터): 색칠 공부 책처럼 굵은 검은 선. `line` 기본값 `normal`이 A4에서 약 1.7mm(`thin` 1.1mm, `bold` 2.4mm)다.
  주인공의 바깥 윤곽은 끊기지 않는 한 줄로 그리고, 끊긴 선 끝은 가까운 선이나 종이 가장자리에 잇는다.
  아무것도 닫지 못하는 짧은 선과 부스러기는 지운다. 그래서 0.3.0보다 선의 수가 적고 배경은 거의 비운다.
  그림(색이 평평한 일러스트)은 Lab 색 경계도 선으로 쓴다. 사진은 색 경계를 주인공 안에서만, 이미 있는 선과 겹치지 않을 때만 더한다
  (두 줄로 겹친 선을 만들지 않는다). 빗금처럼 겹친 선은 지우고 그 자리를 윤곽 한 줄로 둔다.
  그림 속 닫힌 모양 안에 홀로 있는 짧은 선(입, 수염)은 지우거나 바깥 선에 잇지 않고 그대로 둔다.
  종이 가장자리까지 뻗은 곧은 배경 선(바닥 선, 문틀, 깃발 줄)은 주인공 밖 부분을 지운다(협동화도 같다).
  얼굴은 22mm 이상이면 눈·코·입을 다시 그리고(눈 윤곽 안에 칠한 눈동자 하나), 6~22mm면(단체 사진) 윤곽·두 눈·입만 그린 간단한 얼굴,
  6mm보다 작으면 윤곽만 둔다. 간단한 얼굴은 주인공을 찾은 사진에만 그린다(거리 사진에서는 낙서처럼 보이므로 윤곽만). 얼굴 선은 1.3mm보다 가늘지 않다.
  IS-Net이 없거나 주인공을 못 찾으면 가장 큰 닫힌 윤곽을 주인공으로 쓴다. 빈 사진(한 가지 색)은 빈 종이와 `few_lines`.
  빈 사진인지는 원본 크기 그대로 본다: 흰 종이에 작게 그린 가는 선 그림(예: 2400×1800에 5px 하트)은 빈 종이가 되지 않는다.
- 걸리는 시간: 사진 한 장에 대략 5~9초, 사람이 많거나 복잡한 사진은 9~11초(CPU, 시험 PC, 새 프로세스에서 한 장 기준, 메모리 최대 약 1.2GB). 첫 장은 모델을 읽느라 몇 초 더.

### 협동화 (`mural`)

- 사진 한 장 → 도안 → `cols`×`rows` 조각. 결과는 두 파일(`outputs` 순서대로):
  1. `{이름}_협동화_{cols}x{rows}.pdf` — 1쪽은 지도(전체 그림 + 자르는 선 + 조각 번호 + 하는 방법 세 줄),
     2쪽부터 조각마다 A4 한 장(조각 번호와 이름 쓰는 줄은 자르는 선 밖 여백에). 쪽 수 = 1 + 조각 수
     (`per_sheet` 2·4면 1 + ⌈조각 수 ÷ per_sheet⌉). 조각 모양에 따라 종이를 세로·가로로 돌린다.
  2. `{이름}_협동화_{cols}x{rows}_지도.png` — 지도 그림만(한글 문서에 붙여 넣을 용도).
  같은 이름이 있으면 둘이 같은 번호를 받는다: `…_협동화_4x3 (2).pdf`, `…_협동화_4x3_지도 (2).png`.
- 사진은 자르거나 여백을 채우지 않는다. 조각은 모두 같은 크기이고 번호는 왼쪽 위부터 읽는 순서다.
- 도안은 협동화용으로 따로 그린다: 선은 A4 한 장 도안과 같은 방법으로 찾고, 긴 쪽으로 이어 붙는 종이 수(`max(cols, rows)`)가
  많을수록 더 큰 그림, 종이 위에서 더 굵은 선(조각 한 장에서 약 2.2~2.7mm, 2×2는 약 1.7mm). 지도 쪽의 그림 선은 1.2mm보다 가늘어지지 않게 굵힌다(0.3.1).
- `cols`·`rows`가 없으면 `error` `"조각 수를 알 수 없어요"`, 9개 격자가 아니면 `"고를 수 없는 조각 수예요"`.
- `detail`: `"4×3 · 12조각, 13쪽, 1.1MB, 다 붙이면 111×77cm"` (+ 거의 빈 조각이 있으면 `" (거의 빈 조각 2개)"`,
  + 사진이 너무 작거나 어둡거나 선을 거의 못 찾았으면 그 문장).
- PDF는 선 그림을 1비트로 담아 6×5(31쪽)도 10MB를 넘지 않는다.
- `progress`의 `msg`: 도안 단계(위와 같음, 0–60%) → `"조각 나누는 중"` → 조각·지도 그리기 → 저장(60–100%).
- 여러 장을 한 번에 넣으면 사진마다 따로 결과가 나온다(`result` 이벤트가 사진 수만큼).

## plan 규칙

IMG = 읽을 수 있는 이미지, PDF = 읽을 수 있는 PDF (폴더를 펼친 뒤). 위에서부터 먼저 맞는 규칙을 쓴다.

| | 조건 | 결과 |
|---|---|---|
| R7 | `intent`가 `diet` | 분류하지 않는다. 모든 파일이 제 종류의 줄이기 action으로 간다(종류마다 그룹 하나, 떨어진 순서).<br>이미지 + PPTX/DOCX/XLSX → `diet` 그룹 하나(alternatives: 전부 사진이면 `cutout`, `upscale`, `face_blur`, `images_to_pdf`, 오피스 파일이 섞이면 없음)<br>PDF → `pdf_compress` 그룹(alternatives `pdf_to_images`)<br>HWP/HWPX → `hwp_slim` 그룹(alternatives `hwp_to_pdf`)<br>그 밖의 파일은 `skipped` `"이 파일은 용량을 줄일 수 없어요"`. 옛 형식 `.ppt` `.pps` `.doc` `.xls`는 `skipped` `"옛 형식(.ppt) 문서는 줄일 수 없어요. 파워포인트에서 .pptx로 저장한 뒤 다시 넣어 주세요"`.<br>크기는 보지 않는다(작은 파일은 실행할 때 `unchanged`로 답한다). 아래 규칙은 쓰지 않는다. |
| R8 | `intent`가 `coloring` 또는 `mural` | 분류하지 않는다. IMG 전체가 그룹 **하나**(사진마다 결과가 따로 나온다), alternatives는 `cutout`, `upscale`, `face_blur`, `images_to_pdf`.<br>`mural` 그룹에는 늘 `needs: "grid"`와 `grids`(9개)가 붙는다.<br>이미지가 아닌 문서(PDF, 한글, 오피스)는 전부 `skipped` `"사진만 할 수 있어요"`. 모르는 형식은 여느 때처럼 `"아직 못 하는 파일이에요"`. 아래 규칙은 쓰지 않는다. |
| R1 | `intent`가 `cutout` `upscale` `face_blur` `images_to_pdf` | 분류하지 않는다. IMG 전체가 그룹 **하나**: `{action: intent, files: IMG, alternatives: [나머지 사진 작업 셋]}`.<br>예외: `intent`가 `images_to_pdf`이고 IMG와 PDF가 다 있으면 → `{action: "pdf_merge", files: IMG+PDF(떨어진 순서), alternatives: []}` 하나. 이 PDF들은 다시 계획하지 않는다.<br>IMG가 없으면 `intent`는 아무 일도 하지 않는다(PDF는 R4로). 사진이 아닌 파일은 아래 규칙(R4–R6)대로 간다. |
| R2 | `intent` 없음, `merge_many`, IMG+PDF가 2개 이상 | 전부 그룹 **하나**(묻지 않는다).<br>사진만: `images_to_pdf`, alternatives `cutout`, `upscale`, `face_blur`<br>PDF만: `pdf_merge`, alternatives `pdf_to_images`, `pdf_compress`<br>섞임: `pdf_merge`, alternatives 없음 |
| R3 | 남은 IMG가 있다 (사진 1장, 또는 `merge_many: false`) | 질문 그룹 **하나** `kind: "image"`. `choices`는 `cutout`, `upscale`, `face_blur`, `images_to_pdf`, `diet`, `coloring`, `mural`. `grids`도 함께 온다.<br>`recommended`: 얼굴이 보이면 `face_blur`, 작은 그래픽(로고)이면 `upscale`, 그 밖은 `cutout`. 여러 장이면 가장 많은 종류(같으면 얼굴 > 그 밖 > 그래픽). `hint: false`면 분류하지 않고 `null`. |
| R4 | 남은 PDF가 있다 | 2개 이상, `merge_many`: 크기와 상관없이 `pdf_merge` 하나, alternatives `pdf_to_images`, `pdf_compress`<br>2개 이상, `merge_many: false`: 질문 그룹 `kind: "pdf"`, `question` `"PDF N개로 뭘 해드릴까요?"`, `choices`는 `pdf_merge`, `pdf_to_images`, `pdf_compress`<br>1개, 10MB 초과: `pdf_compress`, alternatives `pdf_to_images`<br>1개, 10MB 이하: 질문 그룹 `kind: "pdf"`, `choices`는 `pdf_to_images`, `pdf_compress` |
| R5 | HWP/HWPX (몇 개든, 크기와 상관없이) | `hwp_to_pdf` 그룹 **하나** — 파일마다 PDF 하나씩, 한 번에. 10MB 넘는 파일이 하나라도 있으면 alternatives `hwp_slim`.<br>만든 PDF가 10MB를 넘으면 `hwp_to_pdf`가 스스로 줄인다(공통 규칙). |
| R6 | PPT(X)/DOC(X)/XLS(X) | `office_to_pdf` 그룹 하나 |
| | 그 밖, 열 수 없는 파일 | `skipped` |

- alternatives(계획의 것도, 결과의 것도)에 나오는 사진 작업은 0.2.0의 넷뿐이다. 새 셋은 질문의 `choices`와 `intent`로만 고른다.
- `recommended`는 여전히 `face_blur` / `upscale` / `cutout` 중 하나다(새 셋을 권하지는 않는다).
- `intent`가 없을 때 PDF·한글·오피스 파일은 0.2.0과 똑같이 계획한다(label과 actor만 위 표대로).
- 한 번 떨어뜨린 것에서 질문은 많아야 둘(사진 하나, PDF 하나)이다.
- `question`은 PDF 1개면 `"PDF로 뭘 해드릴까요?"`, 여러 개면 `"PDF N개로 뭘 해드릴까요?"`.
- 분류(얼굴 찾기)는 R3에서 `hint`가 켜져 있을 때만 한다. 결과는 파일별로 기억해 두므로 같은 사진을 다시 물으면 바로 답한다.
  분류하다가 열 수 없는 것으로 드러난 사진은 `skipped`로 간다.
- `merge_many: true`(기본)에서는: 사진 1장 → 질문, 사진·PDF 2개 이상 → 바로 PDF 하나, PDF 1개 → 질문(크면 바로 `pdf_compress`).
- `merge_many: false`에서는 아무것도 저절로 모으지 않는다: 사진은 몇 장이든 질문, PDF는 2개 이상이면 질문(1개는 위와 같다).

대략 걸리는 시간(워커가 떠 있을 때): 사진 1장 질문 0.02–0.2초(처음 한 번은 얼굴 모델을 읽느라 약 1초),
사진 30장 바로 모으기 계획 0.03초, 사진 30장을 분류해야 할 때(`merge_many: false`) 약 3초.

## 모델 파일

- `backend/models/` (작은 것, 프로젝트에 포함): 얼굴 검출(YuNet), 업스케일(Real-ESRGAN anime 6B ONNX),
  도안 선 따기(`informative_contour.onnx`, 17MB, informative-drawings contour style, MIT —
  라이선스 글은 `informative-drawings.LICENSE.txt`)
- `%LOCALAPPDATA%\mdbf-ttukttak\models\` (큰 것, 처음 쓸 때 내려받음): 배경 제거(BiRefNet lite),
  IS-Net general use(179MB: 컬러링 도안·협동화에서 주인공과 배경을 가르는 데 쓴다. 없고 받지도 못하면 그것 없이 그린다)
  내려받는 동안 `progress` 이벤트로 `msg: "처음이라 준비물 챙기는 중 (37%)"`처럼 알린다.
