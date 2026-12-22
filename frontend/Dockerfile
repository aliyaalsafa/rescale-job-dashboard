FROM node:24.24.0-bookworm-slim
WORKDIR /app
# Give node permission to install packages and write its cache and build.
RUN chown node:node /app
USER node

# Cache the install separately from source edits. Keep node_modules in the image.
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY index.html tsconfig.json vite.config.ts wait-for-frontend.mjs ./
COPY src/ src/
COPY tests/ tests/
CMD ["npm", "run", "dev"]
