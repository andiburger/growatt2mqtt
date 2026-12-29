FROM python:3.15-slim

WORKDIR /app

# Create unprivileged user with serial port group membership
RUN useradd --system --user-group --no-create-home --groups dialout growatt

# copy only required files
COPY pyproject.toml requirements.txt README.md ./
COPY src/ ./src/

# install package
RUN pip install --no-cache-dir .

USER growatt

# run the application
CMD ["growatt-run", "-c", "/config/growatt.cfg"]