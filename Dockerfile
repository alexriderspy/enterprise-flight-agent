FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml .
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > req.txt \
    && pip install --no-cache-dir -r req.txt
COPY flight_agent flight_agent
COPY web web
COPY evals evals
RUN useradd --uid 10001 app
ENV TZ=Asia/Kolkata
USER 10001
CMD ["uvicorn", "flight_agent.api:app", "--host", "0.0.0.0", "--port", "8000"]
