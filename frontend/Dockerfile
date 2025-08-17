FROM node:20-alpine
WORKDIR /app
COPY package.json package-lock.json* ./
# (bez RUN npm install)
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
EXPOSE 3000
# CMD niepotrzebny – nadpisujemy go w compose przez `command`
