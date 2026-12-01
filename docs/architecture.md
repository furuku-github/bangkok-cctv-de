# Architecture diagrams

Mermaid sources (GitHub renders them). The same diagrams are embedded in the top-level README.
PNG exports for slides and the video: [`system.png`](system.png), [`lineage.png`](lineage.png),
[`gold_join.png`](gold_join.png). To re-export after editing, render each block (e.g. on mermaid.live).
The PNGs may lag behind the Mermaid sources; the sources are authoritative.

## 1. System: three repos, one shared Drive folder

```mermaid
flowchart LR
    CD[("Course Drive<br/>images zip · cctv_info.csv")]
    OM["Open-Meteo<br/>weather API"]
    BOT["Bank of Thailand<br/>holidays"]
    LD["Longdo Traffic<br/>incidents API"]
    PCD["PCD aqmthai<br/>air quality + rain"]
    BMA["BMA open data<br/>traffic counts"]

    subgraph DE["DE repo (this repo) · Dagster in Docker Compose"]
        BR["Bronze<br/>data/raw/<br/>as received"]
        SV["Silver<br/>data/silver/<br/>clean · typed · checked"]
        GD["Gold<br/>data/gold/<br/>marts"]
    end

    subgraph SH["Shared Google Drive folder · CCTV_share/"]
        SS["silver/<br/>dim_camera · fact_image"]
        DT["detection/<br/>fact_detection"]
        GS["gold/<br/>5 marts"]
    end

    ML["Model repo · DS<br/>train + inference"]
    FE["Frontend repo<br/>dashboard"]

    CD & OM & BOT & LD & PCD & BMA --> BR
    BR --> SV --> GD
    SV -- publish --> SS
    SS --> ML
    ML -- "vehicle counts" --> DT
    DT -- "pull + validate" --> GD
    GD -- publish --> GS
    GS --> FE
```

## 2. Dagster asset lineage

```mermaid
flowchart LR
    classDef bronze fill:#f3e3d3,stroke:#b07a46,color:#3b2a1a
    classDef silver fill:#e8eaed,stroke:#80868b,color:#202124
    classDef gold fill:#fdf1c7,stroke:#c99a06,color:#3d2f00
    classDef share fill:#e2f0e6,stroke:#3c8c55,color:#16351f
    classDef ext fill:#ffffff,stroke:#9aa0a6,stroke-dasharray:4 3,color:#3c4043

    course_drive_raw:::bronze --> cctv_info:::bronze
    course_drive_raw --> cctv_images:::bronze
    admin_boundary:::ext --> dim_camera:::silver
    cctv_info --> dim_camera
    cctv_images --> fact_image:::silver
    dim_camera --> fact_image
    dim_camera --> open_meteo_raw:::bronze
    open_meteo_raw --> weather_hourly:::silver
    bot_holiday_raw:::bronze --> holiday:::silver
    longdo_raw:::bronze --> incident:::silver
    admin_boundary --> incident
    pcd_air_raw:::bronze --> air_hourly:::silver
    air_hourly --> air_station:::silver
    weather_hourly --> air_station
    admin_boundary --> air_station
    air_station --> camera_air_station:::silver
    dim_camera --> camera_air_station
    fact_image --> fact_detection_fake:::silver

    dim_camera --> publish_share_silver:::share
    fact_image --> publish_share_silver
    publish_share_silver --> fact_detection:::ext
    fact_detection --> detection_ingest:::silver
    fact_image --> detection_ingest

    dim_camera --> gold_marts
    fact_image --> gold_marts
    detection_ingest --> gold_marts
    fact_detection_fake --> gold_marts
    weather_hourly --> gold_marts
    incident --> gold_marts
    holiday --> gold_marts
    air_hourly --> gold_marts
    camera_air_station --> gold_marts
    bma_traffic_raw:::bronze --> traffic_survey:::silver
    traffic_survey --> gold_marts

    gold_marts:::gold --> gold_dim_camera:::gold
    gold_marts --> mart_camera_hourly:::gold
    gold_marts --> mart_district_daily:::gold
    gold_marts --> mart_incident:::gold
    gold_marts --> mart_traffic_validation:::gold
    mart_traffic_validation --> publish_share_gold:::share
    gold_dim_camera --> publish_share_gold:::share
    mart_camera_hourly --> publish_share_gold
    mart_district_daily --> publish_share_gold
    mart_incident --> publish_share_gold
    publish_share_silver --> publish_share_gold
```

Dashed boxes are external assets: `admin_boundary` (file placed by hand) and `fact_detection`
(written by the model repo). `gold_marts` is one multi-asset producing the five gold tables; it uses the real
detections once `detection_ingest` accepts a delivery and `fact_detection_fake` otherwise.

## 3. Gold join (one row of `mart_camera_hourly`)

```mermaid
flowchart LR
    FI["fact_image<br/>valid images"] -- image_id --> FDT["fact_detection<br/>n_car · n_motorcycle · n_bus · n_truck"]
    FDT -- "mean per image<br/>camera_id × capture_hour" --> H(("camera × hour"))
    DC["dim_camera<br/>site · khet"] -- camera_id --> H
    W["weather_hourly<br/>nearest grid cell"] -- "rain: label H+1<br/>temp: label H" --> H
    I["incident<br/>≤ 500 m and time overlap"] -- "has_incident_500m<br/>categories" --> H
    HO["holiday"] -- date --> H
    A["air_hourly<br/>nearest PCD station ≤ 5 km"] -- "pm25 · rain_station_mm: label H" --> H
    H --> M["mart_camera_hourly"]
    M --> D["mart_district_daily<br/>khet × day"]
    TS["traffic_survey<br/>junction ≤ 200 m from site"] -- "working-day shares" --> MT["mart_traffic_validation"]
    M --> MT
    M --> MI["mart_incident<br/>±3 h around each incident"]
```
