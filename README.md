# README — Execució del dashboard MT4 amb AXI i `DWX_Server_MT4.mq4`

Aquest projecte és un dashboard local per seguir **EURUSD** en temps real des de **MetaTrader 4**, analitzar operacions, registrar una operació activa i simular trades ficticis.

El codi principal en Python és `test.py` i el connector de MetaTrader és l'**Expert Advisor** `DWX_Server_MT4.mq4`.

## Què fa el projecte

- llig dades de mercat des de MT4
- consulta històrics M5, M15 i H1
- mostra un dashboard web en `http://localhost:5050`
- permet analitzar una operació manualment
- permet registrar una operació activa
- permet generar trades ficticis
- calcula dades bàsiques de compte simulada

Segons el codi, el dashboard treballa amb el símbol **`EURUSD`** i espera trobar els fitxers de comunicació dins de la carpeta **`MQL4/Files/DWX`**. fileciteturn0file0

## Requisits

### 1) Broker i plataforma

- Compte o demo amb **AXI**
- **MetaTrader 4 (MT4)** instal·lat
- Sessió iniciada a MT4 amb el compte del broker AXI
- AutoTrading activat a MT4

### 2) Python

Es recomana:

- **Python 3.10 o superior**
- `pip`

### 3) Dependències Python

Del fitxer `test.py` es veu que calen aquestes llibreries externes:

- `flask`
- `numpy`

La resta (`os`, `json`, `time`, `threading`, `random`, `datetime`) venen amb Python. fileciteturn0file0

## Instal·lació

## 1. Crear entorn virtual

### Windows

```bash
python -m venv .venv
.venv\Scripts\activate
```

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## 2. Instal·lar dependències

```bash
pip install flask numpy
```

Si vols, també pots crear un `requirements.txt` amb aquest contingut:

```txt
flask
numpy
```

I instal·lar-ho així:

```bash
pip install -r requirements.txt
```

## Configuració de MT4

## 1. Obrir la carpeta de dades de MT4

En MT4:

```text
File > Open Data Folder
```

Després entra a:

```text
MQL4\Experts
```

## 2. Copiar l'EA

Copia el fitxer:

```text
DWX_Server_MT4.mq4
```

A aquesta carpeta:

```text
MQL4\Experts
```

Després, dins de MT4:

- obri el **MetaEditor**
- compila `DWX_Server_MT4.mq4`
- comprova que no done errors de compilació

## 3. Crear la carpeta de fitxers compartits

El servidor MT4 usa la carpeta `DWX` dins de `MQL4/Files` per llegir i escriure fitxers com:

- `DWX_Market_Data.txt`
- `DWX_Historic_Data.txt`
- `DWX_Commands_0.txt`, `DWX_Commands_1.txt`, etc. 

Això es veu directament dins de `DWX_Server_MT4.mq4`. fileciteturn0file0

Per tant, assegura't que existeix aquesta ruta:

```text
MQL4\Files\DWX
```

## 4. Carregar l'EA en un gràfic

En MT4:

- obri un gràfic de **EURUSD**
- arrossega l'EA **DWX_Server_MT4** sobre el gràfic
- activa **Allow live trading** si MT4 ho demana
- deixa **AutoTrading** activat

## 5. Revisar paràmetres de l'EA

En el `.mq4` apareixen, entre altres, aquests inputs:

- `MILLISECOND_TIMER = 25`
- `openChartsForBarData = true`
- `openChartsForHistoricData = true`
- `MaximumOrders = 1`
- `MaximumLotSize = 0.01`
- `SlippagePoints = 3`

Si necessites canviar límits o comportament, pots editar aquests valors abans de compilar. 

## Configuració del codi Python

En `test.py` hi ha una ruta fixa cap a la carpeta `DWX` de MT4:

```python
DWX_PATH = r"C:\Users\xxxxx\AppData\Roaming\MetaQuotes\Terminal\xxxxxxxx\MQL4\Files\DWX"
```

Aquesta ruta segurament **no coincidirà** amb el teu ordinador, així que has de canviar-la per la teua. fileciteturn0file0

### Exemple

```python
DWX_PATH = r"C:\Users\EL_TEU_USUARI\AppData\Roaming\MetaQuotes\Terminal\XXXXXXXX\MQL4\Files\DWX"
```

La manera més fàcil d'obtindre-la és:

1. en MT4 fer `File > Open Data Folder`
2. entrar a `MQL4\Files\DWX`
3. copiar la ruta real i enganxar-la a `DWX_PATH`

## Fitxers del projecte

### `test.py`

És el servidor Flask i el dashboard web. Segons el fitxer:

- escolta en el port **5050**
- mostra el panell en `http://localhost:5050`
- envia ordres a MT4 escrivint fitxers `DWX_Commands_*.txt`
- llig dades de mercat i històrics des de la carpeta `DWX` fileciteturn0file0

### `DWX_Server_MT4.mq4`

És l'EA de MT4 que:

- llig les ordres des de `DWX_Commands_*.txt`
- escriu dades de mercat en `DWX_Market_Data.txt`
- escriu històrics en `DWX_Historic_Data.txt`
- treballa amb la carpeta `DWX` dins de `MQL4/Files`

## Com executar-ho

> Important: dins del comentari inicial de `test.py` apareix este flux:
>
> 1. `python suscribir.py`
> 2. `python test.py`
> 3. obrir `http://localhost:5050` fileciteturn0file0
>
> Però en els fitxers que m'has passat **no apareix `suscribir.py`**. Per tant, et deixe dues opcions segons el teu cas.

### Opció A — si tens `suscribir.py`

Executa:

```bash
python suscribir.py
python test.py
```

Després obri al navegador:

```text
http://localhost:5050
```

### Opció B — si només tens `test.py`

Prova directament amb:

```bash
python test.py
```

I després entra a:

```text
http://localhost:5050
```

El mateix `test.py` envia una ordre de subscripció a `EURUSD` quan arranca, així que en molts casos pot funcionar sense un script extra. 

## Flux correcte d'arrancada

L'ordre recomanada és:

1. obrir **MT4** amb el compte **AXI**
2. obrir el gràfic **EURUSD**
3. carregar **DWX_Server_MT4** al gràfic
4. activar **AutoTrading**
5. comprovar que la carpeta `MQL4/Files/DWX` existeix
6. activar l'entorn virtual de Python
7. executar:

```bash
python test.py
```

8. obrir:

```text
http://localhost:5050
```

## Com comprovar que funciona

Si tot està bé:

- MT4 crearà o actualitzarà fitxers dins de `MQL4/Files/DWX`
- el terminal de Python mostrarà alguna cosa com:

```text
MT4 Dashboard — EURUSD · Seguimiento operativo + cuenta + auto
http://localhost:5050
```

- el navegador deixarà de mostrar “Esperando datos de MT4...”
- veuràs valors de `Bid`, `Ask`, `Spread`, RSI, ATR i tendències

## Problemes habituals

### 1. El navegador mostra “Esperando datos de MT4...”

Revisa:

- que MT4 està obert
- que l'EA `DWX_Server_MT4` està carregat en el gràfic
- que **AutoTrading** està actiu
- que `DWX_PATH` apunta a la carpeta correcta
- que existeix `MQL4/Files/DWX`
- que el símbol del gràfic és realment **EURUSD**

### 2. No es generen fitxers `DWX_*.txt`

Normalment és perquè:

- l'EA no està compilat
- l'EA no està en `MQL4/Experts`
- no està attachat al gràfic
- MT4 no té permís o no està escrivint a la carpeta correcta

### 3. Error de mòduls Python

Instal·la les dependències:

```bash
pip install flask numpy
```

### 4. El port 5050 està ocupat

Canvia esta línia en `test.py`:

```python
app.run(host="0.0.0.0", port=5050, debug=False)
```

Per exemple a:

```python
app.run(host="0.0.0.0", port=8000, debug=False)
```

I després entra a:

```text
http://localhost:8000
```

## Notes importants

- El projecte està pensat per a **MT4**, no MT5.
- L'EA és un fitxer **`.mq4`**, així que s'ha de compilar amb **MetaEditor de MT4**.
- El codi està orientat a **EURUSD** per defecte. fileciteturn0file0
- El compte que mostra el dashboard és una **simulació interna** del propi script Python; no implica necessàriament operativa real.

## Execució ràpida

```bash
pip install flask numpy
python test.py
```

Després:

```text
http://localhost:5050
```

## Estructura mínima recomanada

```text
projecte/
├── test.py
├── DWX_Server_MT4.mq4
└── README.md
```