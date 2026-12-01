# Minimal web image for the web tier: a static page served by NGINX on port 80.
# Build and push (operator, after `persistent` is applied):
#   docker build -t <ecr_repository_url>:v1 app/
#   aws ecr get-login-password | docker login --username AWS --password-stdin <registry>
#   docker push <ecr_repository_url>:v1
FROM nginx:1.29-alpine
COPY index.html /usr/share/nginx/html/index.html
EXPOSE 80
