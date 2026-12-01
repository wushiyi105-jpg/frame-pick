"""产品配置：文案、字段、样例和主题只在这里改。"""
from typing import Any

PRODUCT: dict[str, Any] = {
  "name": "Frame Pick",
  "scope": "local",
  "slug": "frame-pick",
  "repo": "frame-pick",
  "pkg": "frame_pick",
  "cn": "照片选片",
  "kicker": "连拍比较与交付名单",
  "headline": "十二张连拍，只留能交付的那几张。",
  "deck": "把同组照片放进一个 ZIP：服务端生成缩略图，同名文件按路径区分，点星比较后每组选交付张；原图只读，导出保留路径和 SHA-256。",
  "action": "生成选片清单",
  "steps": [
    "导入照片 ZIP",
    "按组比较",
    "确认交付名单"
  ],
  "fields": [
    {
      "name": "photos",
      "label": "照片（file,shot,time,rating,rot）",
      "rows": 14
    },
    {
      "name": "decisions",
      "label": "决定（file,decision）",
      "rows": 8
    }
  ],
  "sample": {
    "photos": "file,shot,time,rating,rot\nIMG_01.jpg,S1,10:00:01,5,0\nIMG_02.jpg,S1,10:00:02,3,0\nIMG_03.jpg,S1,10:00:03,4,90\nIMG_04.jpg,S2,10:01:01,2,0\nIMG_05.jpg,S2,10:01:02,5,0\nIMG_06.jpg,S2,10:01:03,1,0\nIMG_07.jpg,S3,10:02:01,4,0\nIMG_08.jpg,S3,10:02:02,4,0\nIMG_09.jpg,S3,10:02:03,0,0\nIMG_10.jpg,S4,10:03:01,3,0\nIMG_11.jpg,S4,10:03:02,5,0\nIMG_12.jpg,S4,10:03:03,2,0",
    "decisions": "file,decision\nIMG_01.jpg,keep\nIMG_05.jpg,keep\nIMG_02.jpg,pick"
  },
  "theme": {
    "bg": "#d9d9d7",
    "surface": "#f4f4f2",
    "ink": "#202020",
    "muted": "#666666",
    "line": "#bdbdb9",
    "accent": "#b5892e",
    "accent2": "#4f6a7a",
    "radius": "2px",
    "font": "system-ui, sans-serif",
    "serif": "Georgia, serif"
  },
  "layout": "board"
}
