# Changelog

## [3.0.0](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.1.4...v3.0.0) (2026-12-16)


### ⚠ BREAKING CHANGES

* **integration:** remove legacy integration implementation

### Features

* **config:** layer defaults, rooms and window overrides ([553e4cc](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/553e4cc15dea15934dbb26afddfaebc2e619c226))
* **config:** use site elevation and rename schutzraum to kinderschutz ([2fb4c37](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2fb4c37682394c1f437aa7e668e0f549d7c2de12))
* **engine:** add resolved readings and solar geometry ([f6e5373](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/f6e5373ebf7bf8cc51ac672ea5e23979bb4f4545))
* **engine:** add thermal model with calibration and warm-up ([034e6fb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/034e6fb505dfa2128c5ceed1137e5ffd1d2d68cb))
* **engine:** calculate poa irradiance and window heat load ([fa1f596](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/fa1f596e28f243bf31f28c38bc7175b61dd6ea4e))
* **engine:** implement legacy rule chain with live and replay policy ([2675b98](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2675b98a01198420d4bae6a55cadba7831658e39))
* follow-ups - archive replay, gaps and minors sweep ([bfbacbb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/bfbacbb0de9e67a2b8e57b0e7f706cd786c7c20a))
* **history:** bound recorder and archive replay ([2efb7ac](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2efb7acbc3b2cb460a5442f77e3393321752d505))
* import legacy windows as draft ([c31ff89](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/c31ff892e198e81d42d8e78da82bec1611a0f4b9))
* **integration:** hold confirmed decisions and expose stable entities ([07b7f1e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/07b7f1edc5466dc34f9b7e8bd5ca6ac4a8d05083))
* **integration:** manage versioned drafts and apply without reload ([8c50e9f](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8c50e9f40dbf3b96e6c6c94dfdda7c5fe59b391d))
* **integration:** resolve inputs and data quality ([3ae31cb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/3ae31cb235982149e432d97b9c4d187c86ae77cb))
* **panel:** add admin sidebar panel and live debug view ([309d29a](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/309d29a48abe66432e07d9239b3d93fd280a87d6))
* **panel:** assign windows to rooms and create windows ([22e5ab9](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/22e5ab910041826cf25bcde6a6c86aecd8d8b87f))
* **panel:** assign windows to rooms and create windows ([064e433](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/064e433f7195dab67cb1dd15942f1b5c63edccc0))
* **panel:** edit rooms and show layered origins ([077580a](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/077580a2e3fb72df14a233cc70f8768e79f5d4a9))
* **panel:** edit signal entity bindings ([1ca75c2](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/1ca75c29d239631755f4ecdedfd121de9a37586b))
* **panel:** explain settings and preview draft effects ([22c0bee](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/22c0bee1d9e54112551deffa7c0e3200620c817f))
* **panel:** remove windows, manage rooms and derive rooms on import ([10dd96c](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/10dd96c13c48477d3b19be981b63c1487c1164aa))
* **panel:** rooms and layered configuration ([ee7e7ea](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/ee7e7eaf2a3951670c8a8b9decb45701b89c0be5))
* **panel:** simulate draft configurations on history ([e0de49f](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/e0de49fc2c1e42081ded611e9faa3f0e55e3c322))
* **thermal:** add panel-driven calibration ([f7d7cc2](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/f7d7cc27d2c97cc1422de6ddd44e9bcbdf8c605f))


### Bug Fixes

* **acceptance:** align table separator, pin draft totals, clarify forecast gap wording ([0ed1a6a](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/0ed1a6a59e7da68087788ee7e46a9a72ac09c8b0))
* **ci:** pin ubuntu-24.04 runners and satisfy hassfest manifest ([80ab48d](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/80ab48d0e904ca7c3c27d18c4b85dee769ac8807))
* **ci:** put repo root on pytest pythonpath ([9fa93ae](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/9fa93ae3d752670878c24e650d3ef556feeb2976))
* config flow and options flow, fix for subentries ([cdd8a72](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/cdd8a7285bdb680612806cd57d440042aaef933f))
* **config:** accept null global indoor and name duplicate room path ([7b77465](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/7b774654ab03ed9fb10f353e6f06b3245db58521))
* **engine-model:** normalize elevation and harden isolation/reference tests ([1806b77](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/1806b7703c0c3876563523a01d4094116ee406ff))
* **engine:** align low-sun night contract and glass overhang shading ([44d45da](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/44d45dadc8f9c962d9b2e5a7fe814018f9ab8be5))
* **engine:** enforce mode-2 mandatory inputs and source provenance ([4e6c509](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/4e6c5091d8eba00126c71ca715fe45ea9db12d54))
* **engine:** tolerate facade azimuths and report load reasons ([b547ddc](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/b547ddcdfae195280f8ab8c1f3703a0664572341))
* **history:** bound row-budget probe, keep epsilon seed, warn non-candidates ([4de7d58](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/4de7d583aec6c16b4ebf6fa824819107185b4594))
* **history:** cover boundary states, statistic units and bounded chunking ([54b5a8e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/54b5a8e9d6c80bfa83cac14ebb258920763e83c8))
* **import:** document and test the save_draft merge contract ([efe4937](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/efe4937bd9683cbbb58dfe9102341ef4e5326b07))
* **import:** guard --output against the input file and JSON-serializability ([8756ca4](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8756ca4131b2b455d9ed3e25f3a773cd22014f08))
* **integration:** exempt persistent maintenance helper from start freshness ([2d81f6e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2d81f6e6120c7bfcfcf15caacf4acb5f5297f949))
* **integration:** make apply atomic and preview side-effect free ([941a2b1](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/941a2b1bedae77d5fd2730bafbdd362bcc3f185e))
* **panel:** add zero-window import entry point ([838a740](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/838a7409ab35b2465a03b02df7032f661dbae53f))
* **panel:** bound simulation work and fix interval/time rendering ([5c60432](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/5c604321c0c0490d1cb21bc5b3a75364561d226c))
* **panel:** clear stale focus field on numeric restore ([2450244](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/245024450b08a18511678b115ecf7e416f976da1))
* **panel:** close draft races and stale metadata renders ([995578e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/995578e43fa1ffa0aa6613bacb8fe5b78c938259))
* **panel:** commit binding inputs on change ([7decd00](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/7decd001201aa65a618f0530388556e06fe68793))
* **panel:** editable defaults, backend origins and safe editor switches ([c2fc643](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/c2fc643bf6839c07898c2ffd9245092155acf2fa))
* **panel:** harden new-window submit and first-import draft meta ([0ec3993](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/0ec399373ae55e45a793c222690fd337d5f15536))
* **panel:** harden polling, rendering and editor freshness ([3a57a36](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/3a57a36d99b6fc10b0c96094d2dac9eaebe33595))
* **panel:** keep editor alive on backend error payloads ([bbc70e0](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/bbc70e0da40cd0431d0aad804c966dc444f9ad41))
* **panel:** register panel only on success and drop mock fallbacks ([beda346](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/beda34644fc4e821490ebff2d18f0c7f269d26a3))
* **panel:** stop mislabelling POA gaps, rule connectors and intervals ([cd520a2](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/cd520a2dedcfff40d10ce290bfce56d63474d4cd))
* pre-merge fixes from final review ([8987a8a](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8987a8a6d7267bb989fe3b3a1e01b77ad198a14c))
* **replay:** bucket archive daily maximum in the site timezone ([71ac525](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/71ac525a8275287b2c0e65fde54abde07783f588))
* **replay:** derive archive forecasts and sharpen the acceptance report ([3520df7](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/3520df72180f2853eb557ba7d3aa98470a343023))
* **replay:** merge archive chunks before day bucketing ([39bb126](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/39bb1268db3596ffe95f31a97cc33b92eaba6c51))
* **runtime:** normalize now and validate restore contract ([c2afd10](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/c2afd102b10a4bd9000118bc17b77f3a4e08a664))
* **simulation:** honest zero-duration UNKNOWN share and rendered load source ([bfd09c4](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/bfd09c4a315179971e9cb69dcc14a4ab5984ccfb))
* **snapshot:** share clear-sky formula and validate bound specs ([6dbab95](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/6dbab95d02468dd18886373ff1d7821cec1b9d2a))
* **tests:** make polling test deterministic without wall-clock timing ([b1b4b16](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/b1b4b160ec370a7107a876dae2bf57c01ab8f457))
* **thermal:** calibrate on contiguous samples and persist with cas ([0c57181](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/0c571819aed7fca9e2ac720ff5b9cdc504005601))
* **thermal:** require excitation and cover warm-up/off-grid calibration ([b9db03e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/b9db03ef36d736709a7fdfc270163c5fb8f3bdb0))
* **websocket:** strict manual input, single series adaptation, own-write event ([3912f9c](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/3912f9c5381bf7ec4fc1629b0da39a05d01c4db9))


### Documentation

* add deployment and shadow-mode runbook ([d15ea77](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/d15ea7732473e36beae1636707fb37a30dda04cb))
* correct panel editing claims in migration guide ([05a9cdb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/05a9cdb44d62bf7a49da0c8d66681b41ad8987e4))
* document rooms and layered configuration ([c675133](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/c675133bd74e807a5256c33cadb89825787451cd))
* fix deployment sequence and intake documentation ([2f2297e](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2f2297ef8fbd8a2b831d6dbc16d58b6b01610af1))
* refresh commit conventions scopes and examples ([ebfa434](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/ebfa434cfc11966c616a48e4adaa2a527e854156))
* use the Marketplace install flow and the correct repository URL ([a11a598](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/a11a598a19ac06bf20748a49f407006a66dd65fd))
* use the Marketplace install flow and the correct repository URL ([8615ab6](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8615ab627b525cb9e9b1cf8f52809796e228e3a4)), closes [#58](https://github.com/jmerifjKriwe/hass-solar-window-system/issues/58)


### Code Refactoring

* **config:** derive engine defaults from SystemConfig fields ([8df2463](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8df246336ff78fec758c0dc0ce08dc9a68cbf377))
* **integration:** remove legacy implementation for rebuild ([a2abf47](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/a2abf477c56e3e62138f0d8c48f59ce1b1b24a70))


### Tests

* **acceptance:** report replay calibration days ([dcdc4b0](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/dcdc4b09f48dbc3509e8d9ba26df03e489231a3b))
* make preview bindings test independent of the sun position ([6698b92](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/6698b92e407abbdad2942d4556bee58ae86bfb65)), closes [#58](https://github.com/jmerifjKriwe/hass-solar-window-system/issues/58)
* **snapshot:** derive entity ids and cover indoor leak and engine UNKNOWN ([78a7598](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/78a75980da6c1086461e1b969d69592b6dfd5aac))
* **snapshot:** prove layered indoor temperature reaches the engine ([59248b7](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/59248b7bbe700c9692549f45c44af5c04ffd4ad0))
* **websocket:** correct stale GHI comment in draft binding test ([f29cf50](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/f29cf50d345b27f88f583ee99782cea64b4984aa))


### Chores

* **ci:** pin release python 3.14.2 ([9430be8](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/9430be84cf17b21af4a1146f0d0c646ab200946f))
* **deps:** bump pytest from 9.0.0 to 9.0.3 ([7bb844d](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/7bb844d7e6dfd221d4fe5d0fcef82cdfe09b206a))
* **deps:** bump pytest from 9.0.0 to 9.0.3 ([dbc71be](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/dbc71bec0cde33738ceddf84960e4ec4f0464733))
* **dev:** align mock sensors with default entity ids ([e4caba6](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/e4caba6a005da43eeb160fc72290dd52525589ba))

## [2.1.4](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.1.3...v2.1.4) (2026-04-12)


### Bug Fixes

* trigger release for HACS ZIP structure fix ([2392970](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2392970b490c9ac44c0aeb63bf24d5ef0d900d27))
* trigger release for HACS ZIP structure fix ([ad62909](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/ad6290972bb8da5f4e92c8baef87f2ba8dcc44b1))


### CI/CD

* commits are not considered user-facing by release-please. ([2392970](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2392970b490c9ac44c0aeb63bf24d5ef0d900d27))
* commits are not considered user-facing by release-please. ([ad62909](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/ad6290972bb8da5f4e92c8baef87f2ba8dcc44b1))
* **workflow:** fix HACS ZIP folder structure ([2e39ac6](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2e39ac6d8eeed6ce7e3c9c38b3f89eabbb8172ae))


### Chores

* **hooks:** add commit-msg hook with full conventional commit support ([e7c8dcb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/e7c8dcb08f1693aa4461acf824cac465d7be67b7))

## [2.1.3](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.1.2...v2.1.3) (2026-04-12)


### Bug Fixes

* **coordinator:** work around ruff format bug with exception syntax ([2e9f394](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2e9f3943f929b31630ea859d055d8685b60b25d3))
* resolve type checking issues and update imports ([8522b61](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8522b61564cd23ac8f2a0aa483e0c47ae3c1de22))
* **tests:** correct DeviceInfo import path for pyright compliance ([91bc464](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/91bc4641dc20f51f84bb6da32c0d70260d2fa12b))

## [2.1.2](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.1.1...v2.1.2) (2026-04-11)


### Bug Fixes

* correct exception syntax and update hacs.json filename ([a1b6a1c](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/a1b6a1c5de4e78ad4878816c8fbf104a79bf8e16))

## [2.1.1](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.1.0...v2.1.1) (2026-04-11)


### Bug Fixes

* **release:** correct release-please config and HACS ZIP structure ([bef1343](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/bef1343b0481fc9ca84e62c5d59a44cbf38e48ee))

## [2.1.0](https://github.com/jmerifjKriwe/hass-solar-window-system/compare/v2.0.1...v2.1.0) (2026-03-04)


### Features

* add commit message validation and improve release automation ([a53cb9c](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/a53cb9cafb689c6c7f228ff813cccd836e16ee1b))
* add coordinator structure ([8948c63](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8948c631611ba2de4facaea2ab858bb4683877ee))
* add core constants and domain setup ([73826f3](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/73826f3cf10f8c150d097950faded5370a6c17cd))
* add project foundation and CI/CD ([4a3c1a8](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/4a3c1a8a0d01dcbf8b2ea8e6c1699b917094cd1d))
* add quality gate, pre-commit hooks, and dev environment setup ([6027c1d](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/6027c1d8ef47e8cd2bf25b9070b8b4011746d3a2))
* add Windows support and update tooling ([6dc0853](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/6dc085322444608d6947a2b4fa711d05e2624eaf))
* implement configuration storage ([1618703](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/1618703ba7d069412dceced3c82a4cbd7e7bb945))
* implement diffuse radiation estimation ([dd52355](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/dd52355c842261b141e0a48064a0984c12ec0d71))
* implement energy sensor entities ([4904258](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/49042580042619019b3b9a2fdf2cc1ccbee1c417))
* implement group and global aggregation ([5a6425d](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/5a6425dc75713d0f0dc1156273858fd2a4431dfa))
* implement main solar calculation update loop ([920a537](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/920a53790936c333f00c2ca14fe22bb7bcf45864))
* implement safe sensor reading ([df13191](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/df1319113efead3ab91294becb3bfb4f036cf15e))
* implement sun visibility calculation ([f7bc7c1](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/f7bc7c1d09f1437b51d2fb12aca3e67e38bcc25f))


### Bug Fixes

* add config flow and fix manifest validation errors ([61fb8b1](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/61fb8b1ef58782b6238e9abed8ca30e653d9c1ca))
* add issue_tracker to manifest.json ([c8e518f](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/c8e518fc021b932d82ce28cb1a407bf4499220e2))
* **config_flow:** resolve pyright errors by removing domain parameter and adding DOMAIN class variable ([2863fee](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/2863fee8bb4a303651bf71e7431a16547bd99e2f))
* correct atan2 parameter order in shade angle calculation ([5abfd73](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/5abfd734d18144caf3eddc82b8ba0226e17e7ac4))
* **hooks:** handle multi-line commit messages correctly ([06477bf](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/06477bfed272a6b5015e333612a06a1a1a02cf61))
* resolve type safety issues in coordinator update loop ([f083063](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/f083063e1caa293c1e43313a02467349515c443c))


### Documentation

* Add comprehensive design document for Solar Window System ([fdc3958](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/fdc395851ec9261945bf3041cd9e75d2c8c09b20))
* add comprehensive documentation ([94081cb](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/94081cbf97f207b6798045a32ce6934400824fb5))
* add comprehensive implementation plan ([8d16037](https://github.com/jmerifjKriwe/hass-solar-window-system/commit/8d160371b2ca1eea626e1c69984438a662adadde))
