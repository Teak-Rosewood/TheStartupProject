import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Text, View } from "react-native";
import { api, Refused, signedIn, SignedOut, signOut, useSignIn } from "../auth";

interface Me { email: string | null; organizations: { id: string; name: string; role: string }[] }

export default function Home() {
  const signIn = useSignIn();
  const [session, setSession] = useState<boolean | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(() => {
    setError(null);
    api<Me>("/me").then(setMe, (e: Error) => {
      // Only a refused session signs out: being offline must not.
      if (e instanceof SignedOut) setSession(false);
      else if (e instanceof Refused && e.type === "account_pending_deletion") setDeleting(true);
      else setError(e.message);
    });
  }, []);

  useEffect(() => { signedIn().then(setSession); }, []);
  useEffect(() => { if (session) load(); }, [session, load]);

  const leave = async () => {
    await signOut();
    setSession(false);
    setMe(null);
    setDeleting(false);
  };
  const keep = async () => {
    try {
      await api("/me/delete/cancel", "POST");
      setDeleting(false);
      load();
    } catch (e) {
      Alert.alert("Could not cancel the deletion", (e as Error).message);
    }
  };
  // Apps that let people create an account must let them delete it from inside the app.
  const confirmDelete = () =>
    Alert.alert("Delete your account?", "You are signed out now, and your data is erased after a grace period. Sign in before then to cancel.", [
      { text: "Keep my account", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: async () => {
          try {
            await api("/me/delete", "POST");
            await leave();
          } catch (e) {
            Alert.alert("Could not delete your account", (e as Error).message);
          }
        },
      },
    ]);

  if (session === null) return null;
  if (!session) return <View style={{ padding: 24 }}><Button title="Sign in" onPress={async () => setSession(await signIn())} /></View>;
  if (deleting)
    return (
      <View style={{ padding: 24 }}>
        <Text>Your account is scheduled for deletion.</Text>
        <Button title="Keep my account" onPress={keep} />
        <Button title="Sign out" onPress={leave} />
      </View>
    );
  return (
    <View style={{ padding: 24 }}>
      {error ? (
        <>
          <Text>Could not load your account: {error}</Text>
          <Button title="Try again" onPress={load} />
        </>
      ) : (
        <Text>{me ? `Signed in as ${me.email}` : "Loading…"}</Text>
      )}
      {me?.organizations.map((o) => <Text key={o.id}>{o.name} ({o.role})</Text>)}
      <Button title="Sign out" onPress={leave} />
      {me && <Button title="Delete my account" color="#b00020" onPress={confirmDelete} />}
    </View>
  );
}
