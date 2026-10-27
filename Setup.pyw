import os

if os.environ.get("AUTOCUT_SETUP_TEST"):
    # Diagnóstico: só extrai o pacote na pasta indicada (sem atalhos, registro nem extensão).
    from autocut import installer
    target = os.environ["AUTOCUT_SETUP_TEST"]
    installer.install(target, False, False, lambda v: None, lambda s: None, register=False)
else:
    from autocut.installer import main

    main()
