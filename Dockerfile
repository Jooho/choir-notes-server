FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Fetch the recognition models now so the first photo does not wait for a download,
# and so the server itself never needs to write into its own program files.
RUN homr --init && python -c "from rapidocr import RapidOCR; RapidOCR()"
# The reader for Korean words is fetched when it first reads something: let it read a word.
RUN python -c "import cv2, numpy; from rapidocr import RapidOCR; from rapidocr.utils.typings import LangRec, ModelType, OCRVersion; \
picture = numpy.full((120, 480, 3), 255, numpy.uint8); cv2.putText(picture, 'choir', (40, 85), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 5); \
RapidOCR(params={'Rec.lang_type': LangRec.KOREAN, 'Rec.ocr_version': OCRVersion.PPOCRV5, 'Rec.model_type': ModelType.MOBILE})(picture)"

COPY app ./app
# The server runs as an ordinary user without rights over the rest of the container.
RUN useradd --system --no-create-home choir
USER choir
ENV HOME=/tmp
EXPOSE 8000
# At most this many connections at once: a crowd of slow uploads cannot tie the server up.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--limit-concurrency", "64", "--timeout-keep-alive", "5"]
