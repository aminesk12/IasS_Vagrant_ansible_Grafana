# Where Ansible runs. It does not run on Windows, so it gets its own container.
FROM python:3.12-slim
RUN apt-get update -q && apt-get install -y -q --no-install-recommends openssh-client >/dev/null && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir ansible==14.7.0
WORKDIR /fleet
ENV ANSIBLE_CONFIG=/fleet/ansible.cfg PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/fleet/fleet.py"]
