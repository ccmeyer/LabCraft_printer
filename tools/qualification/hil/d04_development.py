"""D04 development bootstrap. Disposable experiment, injected transport and explicit runtime."""

from contextlib import closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re

from . import array_fixture, d04, d04_fixture, d04_geometry
from .batch import digest, require

REPO = Path(__file__).resolve().parents[3]


def _external(path):
    path = Path(path)
    require(path.is_absolute() and path == path.resolve(strict=True) and path.is_dir()
            and path != Path.home() and path.parent != path and REPO not in (path, *path.parents)
            and path not in REPO.parents, "Expected a distinct external development directory")
    return path


def _signature(root, file):
    require(file.is_file() and file.resolve(strict=True) == file and root in file.parents,
            "Missing or redirected development file")
    return sha256(file.read_bytes()).hexdigest()


def _geometry(context, store, status):
    from MachineDataVerification import SavedTargetAuthorizationRequest
    from MachineDataTransactions import CURRENT_VERIFIED_STATES

    paths = context.paths
    names = d04_geometry.SOURCES
    hashes = {n: _signature(store.root, paths.config_root / n) for n in names}
    locations, plates, obstacles = (json.loads((paths.config_root / n).read_bytes()) for n in names)
    plate, = (p for p in plates if p["name"] == d04.PLATE)
    identity = dict(machine_id=context.identity.machine_id, machine_uuid=paths.machine_uuid,
                    store_id=store.store_id, hashes=hashes)
    inventory = dict(identity, source="development", locations=locations, plate=[plate], obstacles=obstacles,
                     pending=(paths.metadata_root / "rack-transfer.pending").exists())
    history = dict(identity, targets={})
    values = {"location:home": locations["home"], "location:pause": locations["pause"],
              "rack:primary": {k: locations["rack_position_" + k] for k in ("Left", "Right")},
              "plate:" + d04.PLATE: plate["calibrations"]}
    for key, value in values.items():
        row = context.configuration_state.authorization[key]
        point = value if key.startswith("location:") else next(iter(value.values()))
        decision = context.saved_target_authorizer.authorize(SavedTargetAuthorizationRequest(
            machine_uuid=paths.machine_uuid, target_key=key, target_kind=key.split(":")[0],
            base_value=value, final_coordinates=point, workflow="D04 review", offsets={}))
        require(decision.allowed is True and row["state"] in CURRENT_VERIFIED_STATES,
                f"Unapproved D04 target {key}")
        history["targets"][key] = dict(verified=True, kind=row["kind"], state=row["state"],
            source=row["source_file"], source_file_sha256=row["source_file_sha256"],
            value_sha256=row["value_sha256"])
    return d04_geometry.review(inventory, history, status)


class Development:
    """Keep the configuration lease through retirement. Never infer slot contents from a plan."""

    def __init__(self, context, store, status, folder, serial_factory, installation=None):
        from ApplicationComposition import DEVELOPMENT_HARDWARE_RUNTIME_CONTEXT, DEVELOPMENT_NO_HARDWARE_RUNTIME_CONTEXT
        self.installation = installation
        runtime = (DEVELOPMENT_NO_HARDWARE_RUNTIME_CONTEXT if installation is None
                   else DEVELOPMENT_HARDWARE_RUNTIME_CONTEXT)
        from Controller import Controller
        from RackTransfer import RackHold
        from MachineDataDevelopment import DEVELOPMENT_STORE_FILENAME
        from Model import Model
        from .d04_link import ApplicationMachine, UART_PROFILE

        class RehearsalController(Controller):
            # Keep hardware and updates blocked, but exercise the real durable
            # transfer and queue instead of the desktop simulator's memory flag.
            def _rack_storage(self):
                if getattr(self, "_rack_hold", None) is None:
                    self._rack_hold = RackHold(self.machine_data_paths)
                    self.machine._rack_blocked = self._rack_hold.token is not None
                return super()._rack_storage()

        self.context, self.store, self.folder = context, store, folder
        self.commit = status["local"]["head"]
        paths = context.paths
        self.geometry = _geometry(context, store, status)
        self.files = (store.root / DEVELOPMENT_STORE_FILENAME, paths.base.active_machine_path,
                      paths.identity_path, paths.verification_path, paths.config_root / "Settings.json",
                      *(paths.config_root / n for n in d04_geometry.SOURCES))
        self.history = paths.configuration_head_path
        self.signatures = self._signatures()
        require(self.signatures[-4:-1] == self.geometry.configuration
                and self.signatures[4] == context.settings_raw_sha256, "Changed configuration at bootstrap")
        experiments = folder / "experiments"
        experiments.mkdir()
        self.model = Model(profile=UART_PROFILE, config_root=paths.config_root, experiments_root=experiments,
                           calibration_memory_root=paths.calibration_memory_root,
                           droplet_imager_optics_path=paths.droplet_imager_optics_path,
                           canonical_existing_only=True)
        self.closed = False
        try:
            self.board = ApplicationMachine(self.model, black_box_log_dir=folder, serial_factory=serial_factory)
            self.board.development = self
            controller = RehearsalController if installation is None else Controller
            self.controller = controller(self.board, self.model, profile=UART_PROFILE, runtime_context=runtime,
                saved_target_authorizer=context.saved_target_authorizer, machine_data_paths=paths,
                authorized_machine_context=context, configuration_transactions=context.configuration_transactions,
                configuration_safety_guard=context.configuration_safety_guard)
            self.profile, = (p for p in self.model.print_profiles if p["id"] == "water_droplet")
            self.check()
        except BaseException:
            self.model.shutdown_calibration_subsystem()
            raise

    def _signatures(self):
        history = _signature(self.store.root, self.history) if self.history.exists() else None
        return tuple(_signature(self.store.root, f) for f in self.files) + (history,)

    def check(self):
        c, ctx = self.controller, self.context
        require(not self.closed and c.model is self.model and c.machine is self.board
                and c.authorized_machine_context is ctx and c.machine_data_paths is ctx.paths
                and c.saved_target_authorizer is ctx.saved_target_authorizer
                and c.configuration_safety_guard is ctx.configuration_safety_guard
                and c.configuration_transactions is ctx.configuration_transactions
                and c.runtime_context.is_development
                and c.runtime_context.hardware_access_allowed is (self.installation is not None)
                and not c.runtime_context.updater_access_allowed and self._signatures() == self.signatures,
                "D04 development binding changed")
        if self.installation is not None:
            self.installation.check(self)

    def identity(self):
        self.check()
        array_fixture.water_preset(self.profile)
        c = self.controller
        self.geometry.check_model(c)
        head = d04.check_fixture(c)
        require(head.get_current_volume() == d04_fixture.LOAD_UL, "Confirm the 200 uL Water load")
        em = self.model.experiment_model
        path = Path(em.experiment_dir_path)
        require(path.resolve(strict=True) == path and path.parent == self.folder / "experiments",
                "Unexpected D04 experiment root")
        plate, *_ = d04.project_path(c, head, c.configuration_safety_guard, (500, 500, 500))
        require(plate.targets == self.geometry.targets and plate.plate == d04.PLATE,
                "Changed D04 wells before connection")
        return dict(commit=self.commit, store=self.store.store_id, machine=self.geometry.machine_uuid,
                    geometry=digest(asdict(self.geometry)), configuration=digest(self.signatures),
                    profile=digest(self.profile), plan=plate.plan_id, revision=plate.revision,
                    stock=plate.stock, head=plate.head, calibration=plate.calibration,
                    water=d04_fixture.nominal(em, head, self.profile))

    def close(self):
        self.closed = True
        self.model.shutdown_calibration_subsystem()


@contextmanager
def bootstrap(status, folder, *, serial_factory, installation=None):
    """The default no-hardware rehearsal never inherits a hardware runtime."""
    if installation is not None:
        from .d04_monitored import Installation
        require(type(installation) is Installation, "Unverified D04 installation")
        installation.checkout(REPO)
    from AppVersion import get_app_version
    from MachineData import resolve_machine_data_base
    from MachineDataBootstrap import BootstrapState, MachineDataBootstrap
    from MachineDataDevelopment import load_development_store

    pi = status["pi"]
    selected = pi["development_machine_data"]["selected"]
    config = pi["workflow_config"]
    checkout = pi["development_worktree"]
    local = status["local"]
    require(status["action"] == "status" and not status["blockers"] and config["valid"] is True
            and pi["development_machine_data"]["selection_source"] == "configured"
            and selected["valid"] is True and selected["machine_id"] == config["payload"]["machine_id"] == "LC-001"
            and selected["path"] == config["payload"]["development_machine_data_root"]
            and selected["store_id"] == config["payload"]["development_store_id"]
            and re.fullmatch("[a-f0-9]{40}", local["head"]) and local["head"] == checkout["head"]
            and local["clean"] is local["head_reachable_from_upstream"] is True
            and all(checkout[k] is True for k in ("clean", "registered", "detached")),
            "Missing configured D04 development binding")
    root, folder = _external(selected["path"]), _external(folder)
    store = load_development_store(root)
    require(store.store_id == selected["store_id"] and store.root == root and callable(serial_factory)
            and all(p not in (folder, *folder.parents) and folder not in p.parents
                    for p in (root, store.source_machine_data_root)) and not any(folder.iterdir()),
            "Unexpected D04 store or evidence folder")
    base = resolve_machine_data_base(explicit_root=root, app_local_data_root=folder, repo_root=REPO)
    start = MachineDataBootstrap(base, app_version=get_app_version(REPO), app_commit=local["head"],
                                 deployment_gate_enabled=False)
    require(start.inspect().state is BootstrapState.READY, "D04 development machine is not ready")
    with closing(start.open_ready()) as context:
        require(context.paths.machine_uuid == selected["machine_uuid"] and context.paths.base.root == root,
                "Active development machine changed")
        with closing(Development(context, store, status, folder, serial_factory, installation)) as app:
            yield app
            app.check()
