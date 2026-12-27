trigger AccountTrigger on Account (before update) {
    for (Account acc : Trigger.new) {
        List<Opportunity> opps = [SELECT Id FROM Opportunity WHERE AccountId = :acc.Id];
        if (!opps.isEmpty()) {
            acc.Description = 'Has open opportunities';
        }
    }
}
