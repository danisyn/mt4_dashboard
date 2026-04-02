import os
import time

# Pon tu ruta exacta aquí
DWX_PATH = r"C:\\Users\\danip\\AppData\\Roaming\\MetaQuotes\\Terminal\\17B5FF217FE004B792EFA9D824B75EEC\\MQL4\\Files\\DWX"

# Comando para suscribirse a EURUSD
command = "<:1|SUBSCRIBE_SYMBOLS|EURUSD:>"

command_file = os.path.join(DWX_PATH, "DWX_Commands_0.txt")
with open(command_file, "w") as f:
    f.write(command)

print("Suscripción enviada. Esperando 3 segundos...")
time.sleep(3)

# Verificar que llegaron datos
market_file = os.path.join(DWX_PATH, "DWX_Market_Data.txt")
with open(market_file, "r") as f:
    contenido = f.read()
    print("Contenido de Market Data:")
    print(contenido)