import React, { useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  AppState,
  FlatList,
  Image,
  SafeAreaView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as LocalAuthentication from "expo-local-authentication";
import * as MediaLibrary from "expo-media-library";
import { StatusBar } from "expo-status-bar";
import {
  backgroundUploadFile,
  clearServerConfig,
  getMobileVaultToken,
  loadServerConfig,
  mobileApi,
  MobileMediaItem,
  saveServerConfig,
  ServerConfig,
  setMobileVaultToken,
  thumbUrl,
} from "./api";

type Tab = "library" | "backup" | "vault";

export default function App() {
  const [config, setConfig] = useState<ServerConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<Tab>("library");
  const [appBlurred, setAppBlurred] = useState(false);

  // Pairing state
  const [scanningQr, setScanningQr] = useState(false);
  const [manualUrl, setManualUrl] = useState("");
  const [manualKey, setManualKey] = useState("");
  const [camPerm, requestCamPerm] = useCameraPermissions();

  // Library state
  const [items, setItems] = useState<MobileMediaItem[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  // Backup state
  const [backingUp, setBackingUp] = useState(false);
  const [backupLog, setBackupLog] = useState("");

  // Vault state
  const [pin, setPin] = useState("");
  const [vaultUnlocked, setVaultUnlocked] = useState(false);
  const [vaultItems, setVaultItems] = useState<MobileMediaItem[]>([]);

  useEffect(() => {
    loadServerConfig().then((cfg) => {
      setConfig(cfg);
      setLoading(false);
    });

    const sub = AppState.addEventListener("change", (state) => {
      setAppBlurred(state !== "active");
    });
    return () => sub.remove();
  }, []);

  useEffect(() => {
    if (config && tab === "library") {
      loadLibrary();
    }
  }, [config, tab]);

  async function loadLibrary() {
    setRefreshing(true);
    try {
      const res = await mobileApi.items(90);
      setItems(res.items);
    } catch (err) {
      Alert.alert("Library Error", err instanceof Error ? err.message : "Failed to load");
    } finally {
      setRefreshing(false);
    }
  }

  async function handleQrScanned(data: string) {
    setScanningQr(false);
    try {
      const parsed = JSON.parse(data) as { url: string; api_key: string; pairing_key?: string };
      const cfg: ServerConfig = { url: parsed.url, apiKey: parsed.api_key, deviceName: "iPhone" };
      await saveServerConfig(cfg);
      const pairRes = await mobileApi.pair("iPhone 17 Pro Max", parsed.pairing_key || "qr-paired-key");
      const fullCfg = { ...cfg, deviceId: pairRes.device_id };
      await saveServerConfig(fullCfg);
      setConfig(fullCfg);
    } catch (err) {
      Alert.alert("Pairing Failed", err instanceof Error ? err.message : "Invalid QR code");
    }
  }

  async function handleManualPair() {
    if (!manualUrl.trim() || !manualKey.trim()) return;
    try {
      const cfg: ServerConfig = { url: manualUrl.trim(), apiKey: manualKey.trim(), deviceName: "iPhone" };
      await saveServerConfig(cfg);
      await mobileApi.health();
      setConfig(cfg);
    } catch (err) {
      await clearServerConfig();
      Alert.alert("Connection Failed", err instanceof Error ? err.message : "Could not reach server");
    }
  }

  async function runBackup() {
    const perm = await MediaLibrary.requestPermissionsAsync();
    if (!perm.granted) {
      Alert.alert("Permission Required", "Please allow Photo Library access.");
      return;
    }

    setBackingUp(true);
    setBackupLog("Scanning iPhone photo library...");
    try {
      const assets = await MediaLibrary.getAssetsAsync({ first: 25, sortBy: ["creationTime"] });
      let uploaded = 0;
      for (const asset of assets.assets) {
        const info = await MediaLibrary.getAssetInfoAsync(asset);
        const localUri = info.localUri || asset.uri;
        setBackupLog(`Uploading ${uploaded + 1}/${assets.assets.length}: ${asset.filename}`);
        await backgroundUploadFile(localUri, asset.filename, 1024);
        uploaded += 1;
      }
      setBackupLog(`Backup complete: ${uploaded} item(s) synced.`);
    } catch (err) {
      setBackupLog(`Error: ${err instanceof Error ? err.message : "Upload failed"}`);
    } finally {
      setBackingUp(false);
    }
  }

  async function unlockVaultWithPin(enteredPin: string) {
    try {
      const res = await mobileApi.vaultUnlock(enteredPin);
      setMobileVaultToken(res.vault_token);
      setVaultUnlocked(true);
      setPin("");
      const list = await mobileApi.vaultItems();
      setVaultItems(list.items);
    } catch (err) {
      Alert.alert("Vault Error", err instanceof Error ? err.message : "Incorrect PIN");
    }
  }

  async function unlockWithFaceId() {
    const hasBio = await LocalAuthentication.hasHardwareAsync();
    if (!hasBio) {
      Alert.alert("Biometrics Unavailable", "Enter your Vault PIN instead.");
      return;
    }
    const auth = await LocalAuthentication.authenticateAsync({ promptMessage: "Unlock openVault Private Vault" });
    if (auth.success && pin) {
      await unlockVaultWithPin(pin);
    } else if (auth.success) {
      Alert.alert("Face ID Verified", "Enter your Vault PIN once to start an ephemeral session.");
    }
  }

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color="#6366f1" />
      </View>
    );
  }

  if (appBlurred && vaultUnlocked) {
    return (
      <View style={styles.center}>
        <Text style={styles.title}>openVault Protected</Text>
      </View>
    );
  }

  if (!config) {
    return (
      <SafeAreaView style={styles.container}>
        <StatusBar style="light" />
        <View style={styles.card}>
          <Text style={styles.title}>Pair with openVault</Text>
          <Text style={styles.subtitle}>Open System &amp; Sync on your PC dashboard and scan the QR code.</Text>

          {scanningQr && camPerm?.granted ? (
            <CameraView
              style={styles.camera}
              barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
              onBarcodeScanned={(e) => handleQrScanned(e.data)}
            />
          ) : (
            <TouchableOpacity
              style={styles.button}
              onPress={async () => {
                if (!camPerm?.granted) await requestCamPerm();
                setScanningQr(true);
              }}
            >
              <Text style={styles.buttonText}>Scan Pairing QR Code</Text>
            </TouchableOpacity>
          )}

          <Text style={styles.divider}>Or enter manually</Text>
          <TextInput
            style={styles.input}
            placeholder="Server URL (e.g. http://192.168.1.50:8420)"
            placeholderTextColor="#64748b"
            value={manualUrl}
            onChangeText={setManualUrl}
            autoCapitalize="none"
          />
          <TextInput
            style={styles.input}
            placeholder="API Key"
            placeholderTextColor="#64748b"
            value={manualKey}
            onChangeText={setManualKey}
            autoCapitalize="none"
          />
          <TouchableOpacity style={styles.buttonSecondary} onPress={handleManualPair}>
            <Text style={styles.buttonText}>Connect</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.container}>
      <StatusBar style="light" />
      <View style={styles.header}>
        <Text style={styles.headerTitle}>openVault</Text>
        <TouchableOpacity onPress={() => clearServerConfig().then(() => setConfig(null))}>
          <Text style={styles.link}>Unpair</Text>
        </TouchableOpacity>
      </View>

      <View style={styles.body}>
        {tab === "library" && (
          <FlatList
            data={items}
            keyExtractor={(it) => String(it.id)}
            numColumns={3}
            refreshing={refreshing}
            onRefresh={loadLibrary}
            ListEmptyComponent={<Text style={styles.empty}>No media indexed yet.</Text>}
            renderItem={({ item }) => (
              <Image source={{ uri: thumbUrl(config, item.id) }} style={styles.thumb} />
            )}
          />
        )}

        {tab === "backup" && (
          <View style={styles.card}>
            <Text style={styles.title}>iPhone Backup</Text>
            <Text style={styles.subtitle}>Background-capable uploads to your Windows PC.</Text>
            <TouchableOpacity style={styles.button} disabled={backingUp} onPress={runBackup}>
              <Text style={styles.buttonText}>{backingUp ? "Backing Up..." : "Back Up Recent Photos"}</Text>
            </TouchableOpacity>
            {Boolean(backupLog) && <Text style={styles.log}>{backupLog}</Text>}
          </View>
        )}

        {tab === "vault" && (
          <View style={styles.card}>
            <Text style={styles.title}>Private Vault</Text>
            {!vaultUnlocked || !getMobileVaultToken() ? (
              <>
                <TextInput
                  style={styles.input}
                  placeholder="Enter Vault PIN"
                  placeholderTextColor="#64748b"
                  secureTextEntry
                  keyboardType="number-pad"
                  value={pin}
                  onChangeText={setPin}
                />
                <TouchableOpacity style={styles.button} onPress={() => unlockVaultWithPin(pin)}>
                  <Text style={styles.buttonText}>Unlock with PIN</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.buttonSecondary} onPress={unlockWithFaceId}>
                  <Text style={styles.buttonText}>Face ID</Text>
                </TouchableOpacity>
              </>
            ) : (
              <>
                <Text style={styles.subtitle}>{vaultItems.length} vaulted item(s)</Text>
                <TouchableOpacity
                  style={styles.buttonSecondary}
                  onPress={() => {
                    mobileApi.vaultLock().catch(() => {});
                    setMobileVaultToken("");
                    setVaultUnlocked(false);
                    setVaultItems([]);
                  }}
                >
                  <Text style={styles.buttonText}>Lock Vault</Text>
                </TouchableOpacity>
              </>
            )}
          </View>
        )}
      </View>

      <View style={styles.tabBar}>
        {(["library", "backup", "vault"] as Tab[]).map((t) => (
          <TouchableOpacity key={t} style={styles.tabItem} onPress={() => setTab(t)}>
            <Text style={[styles.tabText, tab === t && styles.tabActive]}>{t.toUpperCase()}</Text>
          </TouchableOpacity>
        ))}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: "#020617" },
  center: { flex: 1, backgroundColor: "#020617", alignItems: "center", justifyContent: "center" },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", padding: 16, borderBottomWidth: 1, borderColor: "#1e293b" },
  headerTitle: { color: "#f8fafc", fontSize: 20, fontWeight: "700" },
  link: { color: "#818cf8", fontSize: 14 },
  body: { flex: 1, padding: 12 },
  card: { backgroundColor: "#0f172a", borderRadius: 16, padding: 20, gap: 12, margin: 12 },
  title: { color: "#f8fafc", fontSize: 18, fontWeight: "700" },
  subtitle: { color: "#94a3b8", fontSize: 13 },
  divider: { color: "#64748b", textAlign: "center", marginVertical: 6 },
  input: { backgroundColor: "#1e293b", color: "#f8fafc", borderRadius: 10, padding: 12, fontSize: 15 },
  button: { backgroundColor: "#4f46e5", borderRadius: 10, padding: 14, alignItems: "center" },
  buttonSecondary: { backgroundColor: "#334155", borderRadius: 10, padding: 14, alignItems: "center" },
  buttonText: { color: "#ffffff", fontWeight: "600", fontSize: 15 },
  camera: { height: 240, borderRadius: 12, overflow: "hidden" },
  thumb: { width: "32%", aspectRatio: 1, margin: "0.66%", borderRadius: 8, backgroundColor: "#1e293b" },
  empty: { color: "#64748b", textAlign: "center", marginTop: 40 },
  log: { color: "#cbd5e1", fontSize: 13, marginTop: 8 },
  tabBar: { flexDirection: "row", borderTopWidth: 1, borderColor: "#1e293b", paddingVertical: 12 },
  tabItem: { flex: 1, alignItems: "center" },
  tabText: { color: "#64748b", fontSize: 12, fontWeight: "700" },
  tabActive: { color: "#818cf8" },
});