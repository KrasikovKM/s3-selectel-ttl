FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
# The npm registry stalls on a share of connections from the build server:
# keep npm's cache between builds and retry instead of failing the deploy.
RUN --mount=type=cache,target=/root/.npm sh -c 'for i in 1 2 3 4 5 6; do npm install && exit 0; sleep 2; done; exit 1'

COPY . .
RUN npm run build

FROM nginx:alpine

# Security updates the base image may not have picked up yet.
RUN apk upgrade --no-cache

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
