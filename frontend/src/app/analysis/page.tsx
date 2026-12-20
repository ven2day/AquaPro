import { HubRedirect } from "@/components/layout/HubRedirect";

export default function AnalysisRedirect() {
  return (
    <HubRedirect
      targetPath="/predictor"
      defaultTab="debate"
      forwardSymbol
      tabMap={{ history: "debate", run: "debate" }}
    />
  );
}
