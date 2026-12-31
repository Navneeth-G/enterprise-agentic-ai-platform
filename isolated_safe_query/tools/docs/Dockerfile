# A small container that makes Word and PDF copies of the Safe Query documents.
# Nothing is installed on the PC itself.
FROM node:22-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive HOME=/tmp

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui librsvg2-bin poppler-utils fonts-liberation fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /tools
COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund

COPY md2docx.js make_docs.sh ./
RUN sed -i 's/\r$//' make_docs.sh && chmod +x make_docs.sh

ENTRYPOINT ["/tools/make_docs.sh"]
