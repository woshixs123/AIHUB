"""The completed epoch count includes patience but excludes best.pt validation."""

import json
import sys
from types import SimpleNamespace

import pytest

from app.services import trainer_worker


@pytest.mark.parametrize("completed", [288, 600])
def test_completed_epochs(tmp_path, monkeypatch, completed):
    callbacks = {}

    class Model:
        def add_callback(self, name, callback):
            callbacks[name] = callback

        def train(self, epochs, patience, **kwargs):
            assert epochs == 600 and patience == 50
            trainer = SimpleNamespace(epoch=completed - 1, epochs=epochs, train_loader=[1])
            callbacks["on_train_epoch_start"](trainer)
            callbacks["on_train_batch_end"](trainer)
            callbacks["on_fit_epoch_end"](trainer)
            # final_eval logs the best model's metrics at the next step.
            trainer.epoch += 1
            callbacks["on_fit_epoch_end"](trainer)
            assert json.loads((tmp_path / "state.json").read_text("utf8"))["epoch"] == completed
            return SimpleNamespace(results_dict={"metrics/mAP50(B)": 0.8})

    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "run_dir": str(tmp_path), "epochs": 600, "train_args": {"patience": 50}, "data": "data.yaml",
    }), encoding="utf8")
    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=lambda _: Model()))
    monkeypatch.setattr(sys, "argv", ["trainer_worker", "--config", str(config)])
    monkeypatch.setattr(trainer_worker, "_LOCALE", "zh")
    assert trainer_worker.main() == 0
    state = json.loads((tmp_path / "state.json").read_text("utf8"))
    assert state["status"] == "finished" and state["progress"] == 1
    assert (state["epoch"], state["epochs"]) == (completed, 600)
    assert state["metrics"]["mAP50"] == 0.8
