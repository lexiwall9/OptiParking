from ultralytics import YOLO


class PlateDetector:
    def __init__(self, model_path):
        self.model = YOLO(model_path)

    def track(self, frame):
        """Track plate candidates while retaining IDs between frames."""
        return self.model.track(
            frame,
            persist=True,
            tracker="bytetrack.yaml",
            conf=0.35,
            iou=0.45,
            imgsz=640,
            verbose=False,
        )
