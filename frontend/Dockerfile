FROM python:3.11-slim

WORKDIR /app

# ป้องกันไม่ให้ Python สร้างไฟล์ .pyc และให้แสดงผล log ทันที
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# ติดตั้ง dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# คัดลอกโค้ดเข้า container (ข้อมูล gold และรูปภาพไม่อยู่ใน image: mount หรือดึงจาก backend)
COPY app.py .
COPY dashboard ./dashboard
COPY .streamlit ./.streamlit
COPY fixtures ./fixtures

EXPOSE 8501

# รัน Streamlit
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
