# 함께 쓰는 라이브러리와 모델

라이선스는 각 프로젝트가 밝힌 대로 적었습니다. 정확한 조건은 각 프로젝트의 라이선스 문서를 확인하세요.
"묶음에 포함"은 배포 압축 파일 안에 들어 있다는 뜻이고, "설치할 때 받음"은 설치 스크립트가
각 공식 배포처에서 사용자 PC로 직접 내려받는다는 뜻입니다.

## 묶음에 포함

| 이름 | 쓰임 | 라이선스 | 출처 |
|---|---|---|---|
| qrcode-generator 2.0.4 | QR 코드 만들기 (`app/vendor/qrcode.mjs`) | MIT | https://github.com/kazuhikoarase/qrcode-generator |
| YuNet 2023mar | 얼굴 찾기 모델 (`backend/models/face_detection_yunet_2023mar.onnx`, 라이선스 글 `YuNet.LICENSE.txt` 함께 포함) | MIT | https://github.com/opencv/opencv_zoo |
| Real-ESRGAN x4plus anime 6B | 4배 키우기 모델, 공식 가중치를 ONNX로 변환 (`backend/models/realesrgan_x4plus_anime_6b.onnx`, 라이선스 글 `Real-ESRGAN.LICENSE.txt` 함께 포함) | BSD-3-Clause | https://github.com/xinntao/Real-ESRGAN |
| informative-drawings contour style (Caroline Chan) | 컬러링 도안·협동화의 선 그림 모델, 공식 가중치를 ONNX로 변환 (`backend/models/informative_contour.onnx`, 라이선스 글 `informative-drawings.LICENSE.txt` 함께 포함) | MIT | https://github.com/carolineec/informative-drawings |

## 설치할 때 받음

| 이름 | 쓰임 | 라이선스 | 출처 |
|---|---|---|---|
| Electron 45 | 화면 엔진 | MIT (Chromium 등 포함 구성 요소는 각자의 라이선스) | https://github.com/electron/electron |
| uv | 파이썬 설치 도구 | Apache-2.0 / MIT | https://github.com/astral-sh/uv |
| Python 3.13 | 처리 엔진 실행 | PSF License | https://www.python.org |
| ONNX Runtime | 모델 실행 | MIT | https://github.com/microsoft/onnxruntime |
| NumPy | 배열 계산 | BSD-3-Clause | https://numpy.org |
| Pillow | 이미지 읽기·쓰기 | MIT-CMU (HPND) | https://python-pillow.org |
| pillow-heif | HEIC 사진 읽기 | BSD-3-Clause (함께 들어 있는 코덱은 각자의 라이선스) | https://github.com/bigcat88/pillow_heif |
| OpenCV (opencv-python-headless) | 얼굴 찾기, 블러 | Apache-2.0 (함께 들어 있는 구성 요소는 각자의 라이선스) | https://opencv.org |
| **PyMuPDF** | PDF 압축·합치기·이미지 변환 | **AGPL-3.0** (또는 Artifex 상용 라이선스) | https://github.com/pymupdf/PyMuPDF |
| pywin32 | 한글·MS 오피스 자동화 | PSF License | https://github.com/mhammond/pywin32 |
| psutil | 프로세스·메모리 확인 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| BiRefNet general lite (ONNX) | 배경 지우기 모델 | MIT | https://github.com/ZhengPeng7/BiRefNet , 배포: https://github.com/danielgatis/rembg |
| IS-Net general use (ONNX) | 배경 지우기 모델(가벼운 대체), 컬러링 도안·협동화에서 주인공과 배경 가르기(처음 쓸 때 받음) | Apache-2.0 | https://github.com/xuebinqin/DIS , 배포: https://github.com/danielgatis/rembg |

## 쓰는 서비스

| 이름 | 쓰임 | 보내는 것 |
|---|---|---|
| is.gd (안 되면 v.gd, tinyurl.com) | 단축주소 만들기 | 줄이려는 주소만 |

한컴오피스 한글과 Microsoft Office는 사용자의 PC에 설치된 것을 그대로 불러 씁니다(이 프로그램에 포함되지 않습니다).
