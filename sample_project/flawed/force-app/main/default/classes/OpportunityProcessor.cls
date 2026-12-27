public class OpportunityProcessor {
    // Hardcoded Salesforce Account ID (should be detected as APEX003)
    private static final String DEFAULT_ACCOUNT_ID = '0015g00000abcDEFGH';

    public void processRecords(List<Opportunity> opps) {
        // Comment mentioning [SELECT Id FROM Account] and '0015g00000ZZZ999AA' must NOT be flagged
        for (Opportunity opp : opps) {
            Account ownerAcc = [SELECT Id, Name FROM Account WHERE Id = :DEFAULT_ACCOUNT_ID LIMIT 1];
            opp.Description = ownerAcc.Name;
            update opp;
        }
    }

    public String classifyDeal(Opportunity opp) {
        if (opp == null) {
            return 'Invalid';
        }
        if (opp.Amount > 100000) {
            if (opp.StageName == 'Closed Won') {
                return 'Enterprise Won';
            } else if (opp.StageName == 'Negotiation') {
                return 'Enterprise Hot';
            } else if (opp.StageName == 'Proposal') {
                return 'Enterprise Active';
            }
        } else if (opp.Amount > 25000) {
            if (opp.StageName == 'Closed Won' && opp.IsClosed) {
                return 'MidMarket Won';
            } else if (opp.StageName == 'Qualification' || opp.StageName == 'Discovery') {
                return 'MidMarket Early';
            }
        } else if (opp.Amount > 5000) {
            return opp.IsWon ? 'SMB Won' : 'SMB Open';
        }
        try {
            return opp.StageName;
        } catch (Exception e) {
        }
        return 'Standard';
    }
}
